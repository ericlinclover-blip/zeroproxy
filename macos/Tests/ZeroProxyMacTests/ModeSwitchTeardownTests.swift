import Darwin
import Foundation
import Network
import XCTest
@testable import ZeroProxyMac

final class ModeSwitchTeardownTests: XCTestCase {
    // 1. 报错文案人话化：绝不把 ANSI 转义码或 FATAL 原文直接甩给用户
    func testHumanizeCoreErrorStripsANSIAndTranslatesPort2080Conflict() {
        let raw = "\u{001B}[31mFATAL\u{001B}[0m[0000] start inbound/mixed[mixed-in]: listen tcp 127.0.0.1:2080: bind: address already in use"
        let stripped = SingBoxEngine.stripANSI(raw)
        XCTAssertFalse(stripped.contains("\u{001B}"))
        XCTAssertTrue(stripped.contains("bind: address already in use"))

        let zh = SingBoxEngine.humanizeCoreError(raw, lang: .zh)
        XCTAssertTrue(zh.contains("2080"), zh)
        XCTAssertTrue(zh.contains("占用"), zh)
        XCTAssertFalse(zh.contains("FATAL"), zh)
        XCTAssertFalse(zh.contains("\u{001B}"), zh)
        XCTAssertFalse(zh.contains("inbound/mixed"), zh)

        let en = SingBoxEngine.humanizeCoreError(raw, lang: .en)
        XCTAssertTrue(en.contains("2080"), en)
        XCTAssertFalse(en.contains("FATAL"), en)

        // 其它 raw FATAL 也不得泄露原文堆栈
        let genericFatal = "\u{001B}[31mFATAL\u{001B}[0m[0002] outbound/vless: dial failed"
        let zhGeneric = SingBoxEngine.humanizeCoreError(genericFatal, lang: .zh)
        XCTAssertFalse(zhGeneric.contains("FATAL"), zhGeneric)
        XCTAssertFalse(zhGeneric.contains("\u{001B}"), zhGeneric)
    }

    // 2. 进程筛选：仅命中 ZeroProxy 自己的 root/普通 sing-box，绝不误杀用户其它代理核心
    func testParseZeroProxySingBoxProcessesIsolatesOwnInstancesOnly() {
        let cfg = "/Users/eric/Library/Application Support/ZeroProxyMac/runtime-config.json"
        let psOut = """
          101     0 /Applications/ZeroProxy.app/Contents/Resources/bin/sing-box run -c /Users/eric/Library/Application Support/ZeroProxyMac/runtime-config.json
          202   501 /Applications/ZeroProxy.app/Contents/Resources/bin/sing-box run -c /Users/eric/Library/Application Support/ZeroProxyMac/runtime-config.json
          303   501 /opt/homebrew/bin/sing-box run -c /Users/eric/.config/other/config.json
          404     0 /usr/sbin/mDNSResponder
          505   501 /usr/local/bin/sing-box run -c /Users/eric/Library/Application Support/ZeroProxyMac/runtime-config.json
        """
        let found = SingBoxEngine.parseZeroProxySingBoxProcesses(psOutput: psOut, configPath: cfg)
        XCTAssertEqual(found, [
            SingBoxEngine.TrackedProcess(pid: 101, uid: 0),
            SingBoxEngine.TrackedProcess(pid: 202, uid: 501),
            SingBoxEngine.TrackedProcess(pid: 505, uid: 501),
        ])
    }

    // 3. 提权回收脚本：核验 ps -ww args、SIGTERM 优雅等待、SIGKILL 回收、DNS 缓存刷新与 /bin/sh -n 语法通过
    func testBuildPrivilegedStopScriptIncludesGracefulTermKillReapAndDnsFlush() throws {
        let script = SingBoxEngine.buildPrivilegedStopScript(pids: [8802, 8801, 8802, -1])
        XCTAssertTrue(script.contains("8801 8802"), script)
        XCTAssertTrue(script.contains("ps -ww -p"), script)
        XCTAssertTrue(script.contains("kill -TERM"), script)
        XCTAssertTrue(script.contains("kill -KILL"), script)
        XCTAssertTrue(script.contains("dscacheutil -flushcache"), script)
        XCTAssertTrue(script.contains("mDNSResponder"), script)

        let sh = Process()
        sh.executableURL = URL(fileURLWithPath: "/bin/sh")
        sh.arguments = ["-n", "-c", script]
        sh.standardOutput = FileHandle.nullDevice
        sh.standardError = FileHandle.nullDevice
        try sh.run()
        sh.waitUntilExit()
        XCTAssertEqual(sh.terminationStatus, 0, "提权回收脚本必须通过 /bin/sh -n 语法校验")
    }

    // 4. 回环端口释放真实内核探测：监听中返回 false，异步关闭后在超时内等到 true
    func testWaitForLoopbackPortsDetectsOccupiedAndReleasedSocket() throws {
        let fd = Darwin.socket(AF_INET, SOCK_STREAM, 0)
        XCTAssertGreaterThanOrEqual(fd, 0)
        var reuse: Int32 = 1
        _ = Darwin.setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &reuse, socklen_t(MemoryLayout<Int32>.size))

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = 0 // 让内核分配空闲临时端口
        addr.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))

        let bindRc = withUnsafePointer(to: &addr) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sockPtr in
                Darwin.bind(fd, sockPtr, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        XCTAssertEqual(bindRc, 0)
        XCTAssertEqual(Darwin.listen(fd, 4), 0)

        var boundAddr = sockaddr_in()
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        let nameRc = withUnsafeMutablePointer(to: &boundAddr) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sockPtr in
                Darwin.getsockname(fd, sockPtr, &len)
            }
        }
        XCTAssertEqual(nameRc, 0)
        let port = UInt16(bigEndian: boundAddr.sin_port)
        XCTAssertGreaterThan(port, 0)

        // 正在 LISTEN 时必须判为占用 (false)
        XCTAssertFalse(SingBoxEngine.isLoopbackTCPPortAvailable(port))
        XCTAssertFalse(SingBoxEngine.waitForLoopbackPortsAvailable([port], timeout: 0.15))

        // 200ms 后关闭监听套接字，waitForLoopbackPortsAvailable 必须在超时内返回 true
        DispatchQueue.global().asyncAfter(deadline: .now() + 0.2) {
            Darwin.close(fd)
        }
        XCTAssertTrue(SingBoxEngine.waitForLoopbackPortsAvailable([port], timeout: 2.0))
        XCTAssertTrue(SingBoxEngine.isLoopbackTCPPortAvailable(port))
    }

    // 5. 切回无感代理：没有 LISTEN 进程时继续等端口排空；别的程序在听则立刻视为冲突
    func testPortDrainWaitsWhenOwnerMissingAndStopsForForeignListener() {
        XCTAssertGreaterThanOrEqual(SingBoxEngine.runtimePortDrainTimeout, 45)
        XCTAssertTrue(SingBoxEngine.shouldKeepWaitingForPortDrain(owner: nil))
        XCTAssertTrue(SingBoxEngine.shouldKeepWaitingForPortDrain(owner: "  "))
        XCTAssertTrue(SingBoxEngine.shouldKeepWaitingForPortDrain(owner: "sing-box"))
        XCTAssertTrue(SingBoxEngine.shouldKeepWaitingForPortDrain(owner: "ZeroProxy"))
        XCTAssertFalse(SingBoxEngine.shouldKeepWaitingForPortDrain(owner: "ClashX"))
        XCTAssertFalse(SingBoxEngine.shouldKeepWaitingForPortDrain(owner: "MacPacket"))
    }

    // 6. lsof 端口占用进程解析
    func testParseLsofPortOwnerExtractsCommandName() {
        let sample = "p12345\ncClashX\n"
        XCTAssertEqual(SingBoxEngine.parseLsofPortOwner(sample), "ClashX")
        XCTAssertNil(SingBoxEngine.parseLsofPortOwner(""))
    }

    // 7. NetworkWatcher 过滤 utun 等虚拟隧道接口，防止 TUN 启停误触发网络变化自愈
    func testNetworkWatcherIgnoresVirtualUtunInterfaces() {
        XCTAssertTrue(NetworkWatcher.isVirtualTunnelInterface("utun4"))
        XCTAssertTrue(NetworkWatcher.isVirtualTunnelInterface("utun0"))
        XCTAssertTrue(NetworkWatcher.isVirtualTunnelInterface("lo0"))
        XCTAssertFalse(NetworkWatcher.isVirtualTunnelInterface("en0"))
        XCTAssertFalse(NetworkWatcher.isVirtualTunnelInterface("en1"))

        let beforeTun = NetworkWatcher.physicalInterfaceSignature(
            status: .satisfied,
            interfaceNames: ["en0", "lo0", "awdl0"]
        )
        let duringTun = NetworkWatcher.physicalInterfaceSignature(
            status: .satisfied,
            interfaceNames: ["en0", "lo0", "awdl0", "utun5", "utun6"]
        )
        let afterWifiToEth = NetworkWatcher.physicalInterfaceSignature(
            status: .satisfied,
            interfaceNames: ["en1", "lo0"]
        )
        XCTAssertEqual(beforeTun, duringTun)
        XCTAssertNotEqual(beforeTun, afterWifiToEth)
    }
}
