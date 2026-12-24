# MyWinc Android

[查看构建检查](https://github.com/mywinc/my_winc_android_pub/actions/workflows/verify.yml)

这里记录 MyWinc Android 的构建检查。运行器核对依赖归档，使用离线 Gradle 解析构建插件和项目依赖，运行单元测试、回环 SSH 测试，并检查未签名 APK 的内容。

仅维护者能从主分支手动发起验证。运行器通过 GitHub 临时链接读取指定提交的归档，核对提交号和完整 Git 文件树，再执行检查。检查不使用正式签名，不上传 APK、源码或原始测试日志。此仓目前不提供软件下载。

## 使用版本标签构建

工作流 `candidate.yml` 由正式标签 `vX.Y.Z` 或候选标签 `vX.Y.Z-rc.N` 触发。普通提交和拉取请求不会触发构建。公仓标签指向工作流版本，私仓同名标签锁定源码。构建前会核对私仓的提交、完整 Git 文件树和应用版本。

工作流、标签、日志和临时附件在公仓可见。运行器只上传经 GnuPG 加密的源码和产物，保留一天。每次调度单独生成传输密钥，公仓无需源仓写入权限。发布机负责核对工作流、附件清单和摘要，确认目标仍为私有仓库后才向其上传明文附件。候选版标为预发布，不替换最新正式版。

### 维护者操作

在同级目录检出两个仓库，将复核过的私仓提交打上版本标签并推送。使用配置好系统 pm 代理、gitas、GnuPG 和 Python 3 的 Linux 发布机，在公仓的干净 main 分支操作。确认工作流已与远端同步，设置 `MYWINC_GITAS_ACCOUNT` 和 `tag` 后执行以下命令。

```bash
state="$HOME/.local/state/mywinc-release/$(basename "$PWD")/$tag"
python3 -I -B ci/release.py "$tag" --state "$state"
```

首次调度会检查私仓标签并推送匹配的公仓标签。构建入队后，脚本删除临时的 `SOURCE_ARCHIVE`、`SOURCE_TREE` 和 `TRANSFER_KEY`。如在此之前意外中断，请先核查这三项及公仓标签和运行记录。不要上传状态目录。

默认只解密检查未签名套件中的 APK、源码提交和各个附件的 SHA-256，随后删除加密的源码快照。未签名套件的密文和本地传输密钥暂时保留。正式签名必须使用项目原有的发布证书，签名凭据不交给公仓构建任务。

等待期间中断，可用同一命令和状态目录继续。工作流修正后要重新构建同一份源码时，使用新目录和递增的尝试编号。以下命令为公仓标签增加 `+ci.2`，保留私仓原版本和之前的构建记录。

```bash
python3 -I -B ci/release.py "$tag" --attempt 2 --state "$state+ci.2"
```

### 可选的离线签名

获得离线签名授权后，可在同一台受信任的 Linux 发布机上对已验证的套件执行签名。设置 `MYWINC_ANDROID_TOOLS` 指向官方 Android SDK 的 `build-tools/35.0.0` 目录。`MYWINC_ANDROID_KEYSTORE`、`MYWINC_ANDROID_STORE_PASS_FILE`、`MYWINC_ANDROID_KEY_PASS_FILE` 分别指定密钥库、库口令文件、密钥口令文件的绝对路径，仅当前用户可读。若库中有多个条目，另设 `MYWINC_ANDROID_ALIAS`。不要把口令内容写进命令行。

在上面的命令末尾加 `--sign-android`，并使用原状态目录。脚本会核验包名、版本、对齐和正式证书指纹，再次核对私仓可见性和每个上传附件的摘要，确认已发布后清理公仓密文和本地传输密钥。公仓工作流不会调用签名脚本。
