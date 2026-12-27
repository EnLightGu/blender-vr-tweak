# SPDX-License-Identifier: GPL-3.0-or-later
"""内核层：网格编辑、撤销栈、XR 会话主循环。

本包只放与 Blender 界面绘制无关的逻辑，可被 ``api.py`` 在无头模式下直接驱动。

约定：
* 子模块之间用显式相对导入（``from . import mesh`` / ``from ..ui import panel``），
  本文件**不做** re-export，避免把导入顺序变成隐式依赖。
"""
