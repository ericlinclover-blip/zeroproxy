package com.zeroproxy.android

import android.content.Context
import android.net.ConnectivityManager
import android.net.DnsResolver
import android.net.LinkProperties
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.VpnService
import android.os.Build
import android.os.CancellationSignal
import android.os.ParcelFileDescriptor
import android.os.Process
import android.system.ErrnoException
import android.system.OsConstants
import io.nekohasekai.libbox.BridgeOptions
import io.nekohasekai.libbox.BridgeSession
import io.nekohasekai.libbox.ConnectionOwner
import io.nekohasekai.libbox.ExchangeContext
import io.nekohasekai.libbox.InterfaceUpdateListener
import io.nekohasekai.libbox.Libbox
import io.nekohasekai.libbox.LocalDNSTransport
import io.nekohasekai.libbox.NeighborUpdateListener
import io.nekohasekai.libbox.NetworkInterfaceIterator
import io.nekohasekai.libbox.Notification
import io.nekohasekai.libbox.PlatformInterface
import io.nekohasekai.libbox.PlatformUser
import io.nekohasekai.libbox.ShellSession
import io.nekohasekai.libbox.StringIterator
import io.nekohasekai.libbox.TunOptions
import io.nekohasekai.libbox.WIFIState
import java.net.Inet6Address
import java.net.InetSocketAddress
import java.net.InetAddress
import java.net.NetworkInterface
import java.net.UnknownHostException
import java.util.concurrent.CancellationException
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.asExecutor
import kotlinx.coroutines.runBlocking
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlin.coroutines.suspendCoroutine
import io.nekohasekai.libbox.NetworkInterface as LibboxNetworkInterface

/**
 * Bridges Android VpnService & ConnectivityManager to sing-box libbox (v1.14.x).
 * Supports both full VPN mode (with a VpnService) and headless ping-only mode (vpnService = null).
 */
class SingBoxPlatformInterface(
    private val context: Context,
    private val vpnService: VpnService? = null,
    private val onTunOpened: ((ParcelFileDescriptor) -> Unit)? = null,
    private val onLog: ((String) -> Unit)? = null
) : PlatformInterface {

    private val connectivityManager: ConnectivityManager by lazy {
        context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
    }

    @Volatile
    private var defaultInterfaceCallback: ConnectivityManager.NetworkCallback? = null

    @Volatile
    private var activeTunPfd: ParcelFileDescriptor? = null

    @Volatile
    private var defaultUnderlyingNetwork: Network? = null

    private val androidLocalDns = object : LocalDNSTransport {
        private val RCODE_NXDOMAIN = 3

        override fun raw(): Boolean = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q

        override fun exchange(ctx: ExchangeContext, message: ByteArray) {
            val net = defaultUnderlyingNetwork ?: findUnderlyingNonVpnNetwork()
                ?: error("missing default non-VPN network")
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                runBlocking {
                    suspendCoroutine<Unit> { continuation ->
                        val resumed = AtomicBoolean(false)
                        val signal = CancellationSignal()
                        ctx.onCancel {
                            signal.cancel()
                            if (resumed.compareAndSet(false, true)) {
                                continuation.resumeWithException(CancellationException())
                            }
                        }
                        val callback = object : DnsResolver.Callback<ByteArray> {
                            override fun onAnswer(answer: ByteArray, rcode: Int) {
                                if (rcode == 0) {
                                    ctx.rawSuccess(answer)
                                } else {
                                    ctx.errorCode(rcode)
                                }
                                if (resumed.compareAndSet(false, true)) {
                                    continuation.resume(Unit)
                                }
                            }

                            override fun onError(error: DnsResolver.DnsException) {
                                val cause = error.cause
                                if (cause is ErrnoException) {
                                    ctx.errnoCode(cause.errno)
                                    if (resumed.compareAndSet(false, true)) {
                                        continuation.resume(Unit)
                                    }
                                    return
                                }
                                if (resumed.compareAndSet(false, true)) {
                                    continuation.resumeWithException(error)
                                }
                            }
                        }
                        DnsResolver.getInstance().rawQuery(
                            net,
                            message,
                            DnsResolver.FLAG_NO_RETRY,
                            Dispatchers.IO.asExecutor(),
                            signal,
                            callback
                        )
                    }
                }
            } else {
                error("raw DNS exchange requires Android Q+")
            }
        }

        override fun lookup(ctx: ExchangeContext, network: String, domain: String) {
            val net = defaultUnderlyingNetwork ?: findUnderlyingNonVpnNetwork()
                ?: error("missing default non-VPN network")
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                runBlocking {
                    suspendCoroutine<Unit> { continuation ->
                        val resumed = AtomicBoolean(false)
                        val signal = CancellationSignal()
                        ctx.onCancel {
                            signal.cancel()
                            if (resumed.compareAndSet(false, true)) {
                                continuation.resumeWithException(CancellationException())
                            }
                        }
                        val callback = object : DnsResolver.Callback<Collection<InetAddress>> {
                            override fun onAnswer(answer: Collection<InetAddress>, rcode: Int) {
                                if (rcode == 0) {
                                    ctx.success(answer.mapNotNull { it.hostAddress }.joinToString("\n"))
                                } else {
                                    ctx.errorCode(rcode)
                                }
                                if (resumed.compareAndSet(false, true)) {
                                    continuation.resume(Unit)
                                }
                            }

                            override fun onError(error: DnsResolver.DnsException) {
                                val cause = error.cause
                                if (cause is ErrnoException) {
                                    ctx.errnoCode(cause.errno)
                                    if (resumed.compareAndSet(false, true)) {
                                        continuation.resume(Unit)
                                    }
                                    return
                                }
                                if (resumed.compareAndSet(false, true)) {
                                    continuation.resumeWithException(error)
                                }
                            }
                        }
                        val qtype = when {
                            network.endsWith("4") -> DnsResolver.TYPE_A
                            network.endsWith("6") -> DnsResolver.TYPE_AAAA
                            else -> null
                        }
                        if (qtype != null) {
                            DnsResolver.getInstance().query(
                                net, domain, qtype, DnsResolver.FLAG_NO_RETRY,
                                Dispatchers.IO.asExecutor(), signal, callback
                            )
                        } else {
                            DnsResolver.getInstance().query(
                                net, domain, DnsResolver.FLAG_NO_RETRY,
                                Dispatchers.IO.asExecutor(), signal, callback
                            )
                        }
                    }
                }
            } else {
                val answer = try {
                    net.getAllByName(domain)
                } catch (_: UnknownHostException) {
                    ctx.errorCode(RCODE_NXDOMAIN)
                    return
                }
                ctx.success(answer.mapNotNull { it.hostAddress }.joinToString("\n"))
            }
        }
    }

    override fun localDNSTransport(): LocalDNSTransport = androidLocalDns

    override fun usePlatformAutoDetectInterfaceControl(): Boolean = vpnService != null

    override fun autoDetectInterfaceControl(fd: Int) {
        vpnService?.protect(fd)
    }

    override fun openTun(options: TunOptions): Int {
        val svc = vpnService ?: error("android: tun inbound requires active VpnService")
        if (VpnService.prepare(svc) != null) {
            error("android: missing VPN permission")
        }

        val builder = svc.Builder()
            .setSession("KestrelTun-SingBox")
            .setMtu(options.mtu)

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            builder.setMetered(false)
        }

        val inet4Address = options.inet4Address
        while (inet4Address.hasNext()) {
            val prefix = inet4Address.next()
            builder.addAddress(prefix.address(), prefix.prefix())
        }

        var hasIpv6Address = false
        val inet6Address = options.inet6Address
        while (inet6Address.hasNext()) {
            val prefix = inet6Address.next()
            builder.addAddress(prefix.address(), prefix.prefix())
            hasIpv6Address = true
        }

        if (options.autoRoute) {
            val dnsMode = runCatching { options.dnsMode?.value }.getOrNull()
            val addedDns = ArrayList<String>()
            if (dnsMode != Libbox.DNSModeDisabled) {
                runCatching {
                    val dnsServers = options.dnsServerAddress
                    while (dnsServers.hasNext()) {
                        val srv = dnsServers.next()
                        if (srv.isNotBlank()) {
                            builder.addDnsServer(srv)
                            addedDns.add(srv)
                        }
                    }
                }
                if (addedDns.isEmpty()) {
                    builder.addDnsServer("172.19.0.2")
                    addedDns.add("172.19.0.2(fallback)")
                }
            }

            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                val inet4Route = options.inet4RouteAddress
                if (inet4Route.hasNext()) {
                    while (inet4Route.hasNext()) {
                        val p = inet4Route.next()
                        builder.addRoute(p.address(), p.prefix())
                    }
                } else {
                    builder.addRoute("0.0.0.0", 0)
                }

                if (hasIpv6Address) {
                    val inet6Route = options.inet6RouteAddress
                    if (inet6Route.hasNext()) {
                        while (inet6Route.hasNext()) {
                            val p = inet6Route.next()
                            builder.addRoute(p.address(), p.prefix())
                        }
                    } else {
                        builder.addRoute("::", 0)
                    }
                }

                val inet4Exclude = options.inet4RouteExcludeAddress
                while (inet4Exclude.hasNext()) {
                    val p = inet4Exclude.next()
                    runCatching {
                        builder.excludeRoute(
                            android.net.IpPrefix(java.net.InetAddress.getByName(p.address()), p.prefix())
                        )
                    }
                }
                val inet6Exclude = options.inet6RouteExcludeAddress
                while (inet6Exclude.hasNext()) {
                    val p = inet6Exclude.next()
                    runCatching {
                        builder.excludeRoute(
                            android.net.IpPrefix(java.net.InetAddress.getByName(p.address()), p.prefix())
                        )
                    }
                }
            } else {
                val inet4Range = options.inet4RouteRange
                if (inet4Range.hasNext()) {
                    while (inet4Range.hasNext()) {
                        val p = inet4Range.next()
                        builder.addRoute(p.address(), p.prefix())
                    }
                } else {
                    builder.addRoute("0.0.0.0", 0)
                }

                if (hasIpv6Address) {
                    val inet6Range = options.inet6RouteRange
                    if (inet6Range.hasNext()) {
                        while (inet6Range.hasNext()) {
                            val p = inet6Range.next()
                            builder.addRoute(p.address(), p.prefix())
                        }
                    } else {
                        builder.addRoute("::", 0)
                    }
                }
            }

            val includePackages = options.includePackage.toList()
            val excludePackages = options.excludePackage.toList()
            if (includePackages.isNotEmpty()) {
                includePackages.forEach { pkg ->
                    if (pkg != svc.packageName) {
                        runCatching { builder.addAllowedApplication(pkg) }
                    }
                }
            } else {
                runCatching { builder.addDisallowedApplication(svc.packageName) }
                excludePackages.forEach { pkg ->
                    runCatching { builder.addDisallowedApplication(pkg) }
                }
            }
        } else {
            runCatching { builder.addDisallowedApplication(svc.packageName) }
        }

        closeTun()
        val pfd = builder.establish() ?: error("android: VpnService.Builder.establish() returned null")
        activeTunPfd = pfd
        onTunOpened?.invoke(pfd)
        onLog?.invoke("[TUN] libbox native TUN opened (fd=${pfd.fd}, mtu=${options.mtu}, stack=gvisor)")
        return pfd.fd
    }

    fun closeTun() {
        runCatching { activeTunPfd?.close() }
        activeTunPfd = null
    }

    override fun findConnectionOwner(
        ipProtocol: Int,
        sourceAddress: String,
        sourcePort: Int,
        destinationAddress: String,
        destinationPort: Int
    ): ConnectionOwner {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val uid = connectivityManager.getConnectionOwnerUid(
                ipProtocol,
                InetSocketAddress(sourceAddress, sourcePort),
                InetSocketAddress(destinationAddress, destinationPort)
            )
            if (uid == Process.INVALID_UID) {
                error("android: connection owner not found")
            }
            val owner = ConnectionOwner()
            owner.userId = uid
            val pkgs = runCatching { context.packageManager.getPackagesForUid(uid)?.toList().orEmpty() }
                .getOrDefault(emptyList())
            owner.userName = pkgs.firstOrNull().orEmpty()
            owner.setAndroidPackageNames(SimpleStringIterator(pkgs))
            return owner
        }
        error("android: findConnectionOwner requires Android Q+")
    }

    override fun startDefaultInterfaceMonitor(listener: InterfaceUpdateListener) {
        closeDefaultInterfaceMonitor(listener)
        val request = NetworkRequest.Builder()
            .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            .addCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN)
            .build()

        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                notifyInterface(network, listener)
            }

            override fun onCapabilitiesChanged(network: Network, networkCapabilities: NetworkCapabilities) {
                notifyInterface(network, listener)
            }

            override fun onLinkPropertiesChanged(network: Network, linkProperties: LinkProperties) {
                notifyInterface(network, listener)
            }

            override fun onLost(network: Network) {
                val active = connectivityManager.activeNetwork
                if (active != null && active != network) {
                    notifyInterface(active, listener)
                } else {
                    runCatching { listener.updateDefaultInterface("", -1, false, false) }
                }
            }
        }
        defaultInterfaceCallback = callback
        runCatching {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                connectivityManager.registerBestMatchingNetworkCallback(request, callback, android.os.Handler(android.os.Looper.getMainLooper()))
            } else {
                connectivityManager.registerDefaultNetworkCallback(callback)
            }
        }
        findUnderlyingNonVpnNetwork()?.let { notifyInterface(it, listener) }
    }

    override fun closeDefaultInterfaceMonitor(listener: InterfaceUpdateListener) {
        val cb = defaultInterfaceCallback ?: return
        defaultInterfaceCallback = null
        runCatching { connectivityManager.unregisterNetworkCallback(cb) }
    }

    private fun findUnderlyingNonVpnNetwork(): Network? {
        val active = connectivityManager.activeNetwork
        if (active != null) {
            val caps = connectivityManager.getNetworkCapabilities(active)
            if (caps != null && caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN) &&
                caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            ) {
                return active
            }
        }
        return runCatching {
            connectivityManager.allNetworks.firstOrNull { net ->
                val caps = connectivityManager.getNetworkCapabilities(net)
                caps != null &&
                    caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN) &&
                    caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            }
        }.getOrNull()
    }

    private fun notifyInterface(network: Network, listener: InterfaceUpdateListener) {
        runCatching {
            val caps = connectivityManager.getNetworkCapabilities(network) ?: return
            if (!caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN)) return
            defaultUnderlyingNetwork = network
            val lp = connectivityManager.getLinkProperties(network) ?: return
            val ifName = lp.interfaceName ?: return
            val ifIndex = runCatching { NetworkInterface.getByName(ifName)?.index ?: -1 }.getOrDefault(-1)
            val isExpensive = !caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED)
            listener.updateDefaultInterface(ifName, ifIndex, isExpensive, false)
        }
    }

    override fun getInterfaces(): NetworkInterfaceIterator {
        val result = ArrayList<LibboxNetworkInterface>()
        val networks = runCatching { connectivityManager.allNetworks }.getOrDefault(emptyArray())
        for (network in networks) {
            runCatching {
                val caps = connectivityManager.getNetworkCapabilities(network) ?: return@runCatching
                if (!caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN)) return@runCatching
                val lp = connectivityManager.getLinkProperties(network) ?: return@runCatching
                val ifName = lp.interfaceName ?: return@runCatching
                val netIf = NetworkInterface.getByName(ifName) ?: return@runCatching

                val boxIf = LibboxNetworkInterface().apply {
                    name = ifName
                    index = netIf.index
                    mtu = runCatching { netIf.mtu }.getOrDefault(1500)
                    type = when {
                        caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> Libbox.InterfaceTypeWIFI
                        caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> Libbox.InterfaceTypeCellular
                        caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> Libbox.InterfaceTypeEthernet
                        else -> Libbox.InterfaceTypeOther
                    }
                    metered = !caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED)
                    var flags = 0
                    if (caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)) {
                        flags = flags or OsConstants.IFF_UP or OsConstants.IFF_RUNNING
                    } else if (runCatching { netIf.isUp }.getOrDefault(true)) {
                        flags = flags or OsConstants.IFF_UP
                    }
                    if (runCatching { netIf.isLoopback }.getOrDefault(false)) flags = flags or OsConstants.IFF_LOOPBACK
                    if (runCatching { netIf.isPointToPoint }.getOrDefault(false)) flags = flags or OsConstants.IFF_POINTOPOINT
                    if (runCatching { netIf.supportsMulticast() }.getOrDefault(false)) flags = flags or OsConstants.IFF_MULTICAST
                    this.flags = flags

                    val addrs = lp.linkAddresses.mapNotNull { la ->
                        val addr = la.address ?: return@mapNotNull null
                        val hostAddr = if (addr is Inet6Address) {
                            addr.hostAddress?.substringBefore("%")
                        } else {
                            addr.hostAddress
                        } ?: return@mapNotNull null
                        "$hostAddr/${la.prefixLength}"
                    }
                    addresses = SimpleStringIterator(addrs)
                    dnsServer = SimpleStringIterator(lp.dnsServers.mapNotNull { it.hostAddress })
                    gateway = SimpleStringIterator(
                        lp.routes
                            .filter { it.destination.prefixLength == 0 }
                            .mapNotNull { it.gateway }
                            .filterNot { it.isAnyLocalAddress }
                            .mapNotNull { it.hostAddress }
                    )
                }
                result.add(boxIf)
            }
        }
        return SimpleNetworkInterfaceIterator(result)
    }

    override fun underNetworkExtension(): Boolean = false

    override fun underAppStore(): Boolean = false

    override fun includeAllNetworks(): Boolean = false

    override fun readWIFIState(): WIFIState? = null

    override fun clearDNSCache() {}

    override fun sendNotification(notification: Notification?) {}

    override fun cancelNotification(identifier: String?, typeID: Int) {}

    override fun startNeighborMonitor(listener: NeighborUpdateListener?) {}

    override fun closeNeighborMonitor(listener: NeighborUpdateListener?) {}

    override fun registerMyInterface(name: String?) {}

    override fun usePlatformShell(): Boolean = false

    override fun checkPlatformShell() {
        error("platform shell not supported")
    }

    override fun openShellSession(
        user: PlatformUser?,
        command: String?,
        environ: StringIterator?,
        term: String?,
        rows: Int,
        cols: Int
    ): ShellSession {
        error("platform shell not supported")
    }

    override fun lookupUser(username: String?): PlatformUser {
        error("lookupUser not supported")
    }

    override fun lookupSFTPServer(): String {
        error("lookupSFTPServer not supported")
    }

    override fun readSystemSSHHostKey(): String {
        error("readSystemSSHHostKey not supported")
    }

    override fun tailscaleHostname(): String = "kestreltun-android"

    override fun usePlatformBridge(): Boolean = false

    override fun createBridge(options: BridgeOptions?): BridgeSession {
        error("platform bridge not supported")
    }

    private fun StringIterator?.toList(): List<String> {
        if (this == null) return emptyList()
        val list = ArrayList<String>()
        while (hasNext()) {
            list.add(next())
        }
        return list
    }
}

class SimpleStringIterator(items: List<String>) : StringIterator {
    private val list = items
    private var idx = 0

    override fun len(): Int = list.size

    override fun hasNext(): Boolean = idx < list.size

    override fun next(): String = list[idx++]
}

private class SimpleNetworkInterfaceIterator(items: List<LibboxNetworkInterface>) : NetworkInterfaceIterator {
    private val iterator = items.iterator()
    override fun hasNext(): Boolean = iterator.hasNext()
    override fun next(): LibboxNetworkInterface = iterator.next()
}
