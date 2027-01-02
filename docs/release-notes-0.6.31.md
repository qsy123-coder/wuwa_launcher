# WuWaLauncher 0.6.31

修复使用启动器时原版（官方安装的）Timbre 打不开的问题。

- 内置隐藏 Timbre 改用独立的 WebView2 用户数据目录
  `%LOCALAPPDATA%\WuWaLauncher\timbre-webview`，不再与官方 Timbre 共用
  `%LOCALAPPDATA%\com.timbre.app\EBWebView`。两个 Timbre 可以同时运行，
  内置后端的窗口仍保持隐藏。
- 官方 Timbre 保持可见、可正常打开。启动器只结束自己路径下的 `timbre.exe`；
  更新组件时窗口守卫跳过更新前已存在的 Timbre 进程。
- 直接导入与影子导入启动的内置 Timbre 同样使用独立 WebView2 目录，停止时只结束
  对应可执行文件路径的进程，不再结束全部同名进程。
- 单元测试 752 个全部通过。

补丁仅替换对应的启动器 EXE。
