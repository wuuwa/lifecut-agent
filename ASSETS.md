# 资源来源与许可

- 人体网格来自 MakeHuman Community，固定于提交 3c701a8e52f09e69922e8b598d23be2d7dfc49e3 的 base.obj。项目使用 D2 Pro 已归一化并保留身体组的 OBJ。源网格为 CC0 1.0。[固定网格](https://github.com/makehumancommunity/makehuman/blob/3c701a8e52f09e69922e8b598d23be2d7dfc49e3/makehuman/data/3dobjs/base.obj) · [MakeHuman 资源许可](https://www.makehumancommunity.org/about/license.html)
- 从项目根目录运行 python3 ops/convert-d2-body.py。脚本读取 frontend/proto/shared/human-body.obj，保留其归一化坐标与点索引，三角化面并生成面积加权单位法线，再输出 glTF 2.0 二进制和同一网格的正面 PNG。
- 正式资源 frontend/public/models/makehuman-d2.glb 实测 **482,444 字节（约 471.1 KiB）**，包含 13,380 个顶点、26,756 个三角面。SHA-256 为 5a7e4d7fa5a01563f2e77e4cf8271acb579252d266663ce73458399687721e80。输入 OBJ 的 SHA-256 为 5f25d998ad1b9e2cd2517119156f114e7b1fed3294575533e3a0e7b41af08d74。
- 运行时热光着色器在 frontend/src/human.tsx，锚点与命中区域在 frontend/src/body-map.ts。登录页和无 WebGL 状态使用脚本输出的 makehuman-d2-front.png。颜色为人体示意的视觉编码。
- Three.js、React Three Fiber、React 和 Vite 的许可证为 MIT。图标来自 lucide-react，包附带 ISC 许可与源图标许可说明。字体使用系统可用字体。
