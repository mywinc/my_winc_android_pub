# MyWinc Android

[查看构建检查](https://github.com/mywinc/my_winc_android_pub/actions/workflows/verify.yml)

这里记录 MyWinc Android 的构建检查。运行器核对依赖归档，使用离线 Gradle 解析构建插件和项目依赖，运行单元测试、回环 SSH 测试，并检查未签名 APK 的内容。

仅维护者能从主分支手动发起验证。每次使用指定的源码版本和独立的只读权限。检查不使用正式签名，不上传 APK、源码或原始测试日志。此仓目前不提供软件下载。
