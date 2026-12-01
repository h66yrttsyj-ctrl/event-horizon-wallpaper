# 事件视界 · 黑洞壁纸工作室

GitHub 仓库：https://github.com/h66yrttsyj-ctrl/event-horizon-wallpaper  ·  Release：https://github.com/h66yrttsyj-ctrl/event-horizon-wallpaper/releases/tag/v1.1.0

把一颗会自转、会呼吸、还能用手拖动的黑洞放进 Windows 桌面。

程序提供两种模式：

- **静态壁纸**：CPU 逐像素积分光线，生成 3200 × 2000 的引力透镜、吸积盘、多普勒增亮与光子环，一键设为桌面。
- **动态壁纸**：OpenGL 实时渲染，挂在 Explorer 的 WorkerW 图层、桌面图标下方。黑洞会持续旋转吸积盘；在桌面空白处按住左键拖动，可以实时改变观察角度。
- **开机自启**：右上角「开机自启」开关，登录 Windows 后自动打开工作室、恢复上次设置，并接着启动上次开着的动态壁纸。

所有渲染都在本机离线完成，不需要联网，也不会上传任何东西。

![界面预览](ui-preview.png)

## 快速开始

1. 双击 **`事件视界.exe`**。
2. 选择色系，拖动「观测倾角 / 自转速度 / 亮度 / 色温 / 光晕」。
3. 点 **「设为桌面壁纸」**，等待高画质渲染完成。
4. 想换成动态的，点右上角的 **「动态壁纸」开关**。

动态壁纸启动后：

- 在桌面空白处 **按住左键拖动**，可改变黑洞的观察角度；上下拖动改变倾角，左右拖动改变方位。
- 动态壁纸开启时，桌面空白处的 Windows 框选会被临时禁用，拖动只旋转黑洞；图标单击和图标拖动仍然正常。关闭动态壁纸后恢复框选。
- 按 **`Ctrl + Alt + B`** 随时停止动态壁纸，回到静态壁纸。
- 再点一次右上角开关也可以停止；关闭工作室窗口不会停止动态壁纸。

## 参数

| 参数 | 作用 |
| --- | --- |
| 观测倾角 | 相机相对吸积盘平面的高度。数值越小越接近“侧视”，透镜弧越明显。 |
| 自转速度 | 黑洞自旋 `a`（0–0.98）。提高后内盘 ISCO 向里收缩、框架拖曳增强，会出现更亮更细的内环。 |
| 吸积盘亮度 | 调整盘的曝光。过高会丢失金色层次。 |
| 色温 | 内盘温度。5200 K 偏橙红，9200 K 偏金白，14000 K 偏冷蓝。 |
| 光晕强度 | 电影感的 bloom / 高光扩散。 |

## 开机自启

打开右上角「开机自启」后，程序会写入当前用户的启动项（不需要管理员权限）：

- 每次修改参数、预设、画质或自转速度，都会在约 0.35 秒后自动保存，不需要正常关窗。
- 动态壁纸的观察角度每 2 秒保存一次。
- 开机后程序以 --autostart 启动，读取上次的 settings.json，并恢复动态壁纸的开关状态。
- 如果移动了程序文件夹，下次启动会自动更新启动项路径。

## 输出位置

- 静态壁纸文件：`%LOCALAPPDATA%\EventHorizon\current-wallpaper.bmp`
- 自动保存的 PNG：`%USERPROFILE%\Pictures\EventHorizon\`
- 设置文件：`%LOCALAPPDATA%\EventHorizon\settings.json`
- 动态壁纸参数 / 日志：`%LOCALAPPDATA%\EventHorizon\live_params.json`、`live.log`

如果系统限制了这些目录的写入，程序会自动回退到其他可写目录，并在界面中正常提示。

## 技术说明

- 静态渲染单位取史瓦西半径 `Rs = 1`、`M = 0.5`；自转使用 Kerr 近似：按自旋计算顺行 ISCO、Kerr 轨道角速度、框架拖曳相位与多普勒/引力红移。
- 每像素用辛积分推进零测地线，撞击 `r < 1` 的光线形成黑洞阴影；逃逸光线采样程序化星场和银河带。
- 吸积盘为赤道面上的薄盘，包含相对论多普勒 `δ³` 增亮、引力红移 `sqrt(1-1/r)`，以及基于 FFT 噪声与域扭曲的湍流纹理。
- 吸积盘纹理不使用 `Ω(r)·t` 的差动相位，而是多层各向同性 Cartesian 噪声的刚性旋转；因此不会随时间卷绕成同心环或螺旋纹，只有物理上的光子环会保留。
- 静态后期包含 HDR bloom、ACES 色调映射、暗部冷调、暗角和抖动，避免大面积渐变出现色带。
- 动态模式使用 OpenGL 3.3 片段着色器实时积分同一套光线方程，加上抗锯齿星场、吸积盘噪声和两级 bloom；窗口通过 `SetParent` 挂到 Explorer 的 WorkerW 壁纸层。
- 鼠标拖动通过全局按键/光标轮询实现，并用 `WindowFromPoint` 确认指针在桌面而不是其他应用上；因此不会在操作普通窗口时误转视角。
- 界面使用 Tkinter + Pillow，静态渲染核心使用 NumPy，动态渲染使用 ModernGL + GLFW；打包为单文件 Windows 可执行程序。

## 从源码运行

需要 Windows 10/11 64 位、Python 3.10+、支持 OpenGL 3.3 的显卡驱动。

```powershell
pip install -r requirements.txt
python app.py
```

动态模式需要额外安装：

```powershell
pip install glfw moderngl
```

打包：

```powershell
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --onefile --windowed --name EventHorizon ^
  --icon assets\icon.ico --add-data "assets;assets" --version-file version_info.txt ^
  --hidden-import live_wallpaper --collect-all glfw --collect-all moderngl ^
  --collect-all glcontext app.py
```

## 常见问题

**第一次启动较慢？**  
单文件程序需要先把运行库解压到临时目录，通常 2–4 秒；之后预览生成约 3 秒。

**点击应用后壁纸没变？**  
如果安装了 Wallpaper Engine、动态壁纸或企业桌面策略，Windows 的壁纸接口可能被接管。先退出这类软件，再点一次「设为桌面壁纸」。

**动态壁纸启动失败？**  
确认显卡驱动支持 OpenGL 3.3。程序会把失败原因写入 `%LOCALAPPDATA%\EventHorizon\live.log`。

**多显示器？**  
静态壁纸按虚拟桌面尺寸渲染，并使用“跨显示器 / 填充”方式设置；动态窗口覆盖整个虚拟桌面。

**动态壁纸会不会挡住图标或窗口？**  
不会。它挂在桌面图标下方；普通窗口始终在它上面。拖动只在指针位于桌面时生效。

**杀毒软件误报？**  
PyInstaller 单文件程序偶尔会被启发式扫描误判。源码在本目录的 `源码` 文件夹中，可自行审查、运行或重新打包。

---

版本 1.2 · 2026


