# SPDX-License-Identifier: GPL-3.0-or-later
"""XR 输入层：OpenXR action set、手柄位姿与笔尖解算。

``actions`` 只管注册 action set / 读取手柄状态，不碰网格；
``tip`` 把 grip/aim 位姿换算成世界空间的笔尖位置，供 ``core.session`` 使用。
"""
