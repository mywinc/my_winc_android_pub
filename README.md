# MyWinc Android

[查看构建检查](https://github.com/mywinc/my_winc_android_pub/actions/workflows/verify.yml)

这里记录 MyWinc Android 的构建检查。运行器核对依赖归档，使用离线 Gradle 解析构建插件和项目依赖，运行单元测试、回环 SSH 测试，并检查未签名 APK 的内容。

仅维护者能从主分支手动发起验证。运行器通过 GitHub 临时链接读取指定提交的归档，核对提交号和完整 Git 文件树，再执行检查。检查不使用正式签名，不上传 APK、源码或原始测试日志。此仓目前不提供软件下载。

## 候选版构建

`candidate.yml` 仅由版本标签 `vX.Y.Z` 和 `vX.Y.Z-rc.N` 触发。普通提交和拉取请求不触发构建。标签指向这个仓库的工作流版本。运行器校验同名开发标签对应的归档、完整 Git 文件树和应用版本，检查失败时不交付。

GitHub 上的工作流、版本号、步骤名称、日志和临时附件对外可见。跨作业传递的源码和产物只上传 GnuPG 加密文件，密钥按次生成，保留期为一天。运行器不接收开发仓库写入令牌。明文产物只提交到私有开发仓库的 Release，候选版不替换最新正式版。

维护者须检查构建代码和工作流后再调度。Linux 发布机使用系统 pm 代理和由 `MYWINC_GITAS_ACCOUNT` 指定的 gitas 账号，两个仓库在同一父目录。私有版本标签须已推送。保持公开工作流仓库的 main 干净并与远端一致。依次运行以下命令，状态目录需位于仓库之外、每次单独创建。

```bash
state="$HOME/.local/state/mywinc-release/$(basename "$PWD")/$tag"
python3 -I -B ci/start.py "$tag" --state "$state"
```

脚本核对本地和远端标签后，将临时归档链接、树标识和传输密钥通过标准输入设置到 Actions，推送同名公仓标签。任务入队后立即删除临时配置。若进程意外中断，请核对本仓 `SOURCE_ARCHIVE`、`SOURCE_TREE` 和 `TRANSFER_KEY` 已清除。不要复用旧标签、上传状态目录或在验证前删除它。测试通过后，发布机检查运行记录、来源、附件白名单和摘要，仅在目标仍为私有仓库时创建和核验草稿。

```bash
python3 -I ci/publish.py "$tag" "$(cat "$state/run.id")" --state "$state"
```

上面的命令仅验证加密套件，不签名或发布。Android 正式版必须使用既有的发布证书，并在发布前校验证书指纹。
