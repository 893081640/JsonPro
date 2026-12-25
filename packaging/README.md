# 分发清单（winget / Scoop）

这里的清单都由 `make_manifests.py` 生成，**不要手改**：发新版本后重跑一次脚本，
版本号、下载地址、SHA256 会一起更新。

## 生成

打包出 zip 之后：

```powershell
python packaging/make_manifests.py --version 5.2 --zip dist/JsonPro-v5.2-win64.zip
```

- 默认写回 `packaging/winget/`（4 个 yaml）和 `packaging/scoop/jsonpro.json`
- 没有 zip 在手时也可以 `--sha256 <64 位十六进制>` 直接填哈希
- `--date 2026-12-14` 可指定 winget 的 ReleaseDate；`--out D:\tmp\m` 可输出到别的目录

## winget

清单：`packaging/winget/JsonPro.JsonPro.yaml`、`...installer.yaml`、两个 `...locale.*.yaml`，
清单版本 1.6.0，安装方式是 `zip` + 内嵌 `portable`（注册 `JsonPro` 与 `jbcli` 两个命令别名）。

本地验证（需要 Windows 10 1809+ 自带的 App Installer / winget）：

```powershell
winget validate --manifest packaging\winget
winget install --manifest packaging\winget
```

提交到社区仓库：

1. fork `microsoft/winget-pkgs`
2. 把 4 个文件放到 `manifests/j/JsonPro/JsonPro/<版本号>/`（文件名保持不变）
3. 提 PR，等自动校验与审核

## Scoop

清单：`packaging/scoop/jsonpro.json`。解压目录 `JsonPro/`，挂出 `JsonPro` 快捷方式，
`bin` 里加了 `JsonPro` 与 `jbcli` 两个命令。

本地安装验证：

```powershell
scoop install .\packaging\scoop\jsonpro.json
scoop uninstall jsonpro
```

长期分发推荐建一个独立的 bucket 仓库（例如 `893081640/scoop-bucket`），
把 `jsonpro.json` 放到仓库根目录，用户：

```powershell
scoop bucket add jsonpro https://github.com/893081640/scoop-bucket
scoop install jsonpro
```

`checkver` 读 GitHub Releases 的最新 tag；`autoupdate` 只改下载地址，Scoop 会在
`scoop update` 时重新计算 hash。若希望完全可控，发版后重跑本目录脚本并把新清单
同步到 bucket 仓库即可。
