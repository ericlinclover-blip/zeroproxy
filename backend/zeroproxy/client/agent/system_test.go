package main

import (
	"os"
	"path/filepath"
	"testing"
)

// mkProc 在 root 下造一个假 /proc 条目: <root>/<pid>/comm + cmdline (cmdline 按真机形态
// 以 NUL 分隔参数)。返回 entries 供 daeProcRunning 用。
func mkProc(t *testing.T, root string, pids map[string][2]string) []os.DirEntry {
	t.Helper()
	for pid, cc := range pids {
		d := filepath.Join(root, pid)
		if err := os.MkdirAll(d, 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(d, "comm"), []byte(cc[0]+"\n"), 0o644); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(d, "cmdline"), []byte(cc[1]), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	entries, err := os.ReadDir(root)
	if err != nil {
		t.Fatal(err)
	}
	return entries
}

// daeRunning 的三级判据里, 中间那一级 (翻 /proc) 正是 Go 与 shell/cgi 分叉的地方:
// 脚本形态的 dae comm=sh, pidof 打不中, 必须按 cmdline 找; comm==dae (真机 ELF) 走快路。
// 本机 (macOS) 没有 /proc, 这段逻辑只能用假目录验 —— 真 /proc 路径由 CI 的 drill 实跑。
func TestDaeProcRunning(t *testing.T) {
	const dir = "/etc/zeroproxy"
	const other = "/srv/zp"

	t.Run("脚本形态的 dae: comm=sh, 按 cmdline 命中", func(t *testing.T) {
		root := t.TempDir()
		entries := mkProc(t, root, map[string][2]string{
			"123": {"sh", dir + "/perf/dae\x00run\x00-c\x00" + dir + "/perf/dae.dae\x00"},
			"456": {"nginx", "/usr/sbin/nginx\x00-g\x00daemon\x00"},
		})
		if !daeProcRunning(root, entries, dir) {
			t.Fatal("cmdline 里的脚本形态 dae 没被找到")
		}
	})

	t.Run("ELF 形态的 dae: comm==dae, 快路命中 (与 dir 无关)", func(t *testing.T) {
		root := t.TempDir()
		entries := mkProc(t, root, map[string][2]string{
			"789": {"dae", "/usr/bin/dae\x00run\x00"},
		})
		if !daeProcRunning(root, entries, other) {
			t.Fatal("comm==dae 的进程没被找到")
		}
	})

	t.Run("目录不对: cmdline 命中不了, comm 也没有 → 不在", func(t *testing.T) {
		root := t.TempDir()
		entries := mkProc(t, root, map[string][2]string{
			"123": {"sh", dir + "/perf/dae\x00run\x00"},
		})
		if daeProcRunning(root, entries, other) {
			t.Fatal("别的运行目录的 dae 不该算在这台机器头上")
		}
	})

	t.Run("没有 dae: 全不在", func(t *testing.T) {
		root := t.TempDir()
		entries := mkProc(t, root, map[string][2]string{
			"1":   {"init", "/sbin/init\x00"},
			"456": {"nginx", "/usr/sbin/nginx\x00-g\x00daemon\x00"},
		})
		if daeProcRunning(root, entries, dir) {
			t.Fatal("没有 dae 的机器不该报在跑")
		}
	})

	t.Run("边界: 非数字条目跳过 / 缺 cmdline 不炸 / daev2 不误匹配", func(t *testing.T) {
		root := t.TempDir()
		// 非数字条目 (真 /proc 里有 self 之类的杂物): 就算 comm==dae 也不算进程。
		if err := os.MkdirAll(filepath.Join(root, "self"), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(root, "self", "comm"), []byte("dae\n"), 0o644); err != nil {
			t.Fatal(err)
		}
		// 数字条目但缺 cmdline (内核线程等): 不该炸。
		if err := os.MkdirAll(filepath.Join(root, "2"), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(root, "2", "comm"), []byte("kworker\n"), 0o644); err != nil {
			t.Fatal(err)
		}
		// daev2: 名字是 dae 的前缀延伸, cmdline 不该被 "dae run" 误中。
		if err := os.MkdirAll(filepath.Join(root, "3"), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(root, "3", "comm"), []byte("sh\n"), 0o644); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(root, "3", "cmdline"), []byte(dir+"/perf/daev2\x00run\x00"), 0o644); err != nil {
			t.Fatal(err)
		}
		entries, err := os.ReadDir(root)
		if err != nil {
			t.Fatal(err)
		}
		if daeProcRunning(root, entries, dir) {
			t.Fatal("杂物条目/缺文件/daev2 都不该让判据说在跑")
		}
	})
}