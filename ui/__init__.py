# SPDX-License-Identifier: GPL-3.0-or-later
"""表现层：场景 overlay 与贴在左手柄上的悬浮面板。

这里的模块会创建/销毁 Blender 物体与材质，必须在会话停止时把场景还原干净
（见 ``session.stop`` 与 ``__init__.unregister``）。

约定：面板材质与文字由 ``panel`` 负责，公共材质入口在 ``overlay._material``；
``panel`` 在函数内延迟导入 ``overlay``，以避开包初始化期的循环依赖。
"""
