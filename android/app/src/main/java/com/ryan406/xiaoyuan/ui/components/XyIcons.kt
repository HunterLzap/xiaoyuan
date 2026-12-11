package com.ryan406.xiaoyuan.ui.components

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathFillType
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.unit.dp

/**
 * 官方 Lucide v0.469.0 图标集（24dp，stroke-width = 2，圆形端点/转角，无填充）。
 *
 * 路径由 `lucide.min.js` 的 `icons.*` 子节点数据自动生成，禁止手写简笔画或外网 CDN。
 */
object XyIcons {
    val Menu: ImageVector = lucideIcon(
        "XyMenu",
        "M4 12 L20 12",
        "M4 6 L20 6",
        "M4 18 L20 18",
    )
    val Plus: ImageVector = lucideIcon(
        "XyPlus",
        "M5 12h14",
        "M12 5v14",
    )
    val ArrowLeft: ImageVector = lucideIcon(
        "XyArrowLeft",
        "m12 19-7-7 7-7",
        "M19 12H5",
    )
    val ArrowUp: ImageVector = lucideIcon(
        "XyArrowUp",
        "m5 12 7-7 7 7",
        "M12 19V5",
    )
    val Mic: ImageVector = lucideIcon(
        "XyMic",
        "M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z",
        "M19 10v2a7 7 0 0 1-14 0v-2",
        "M12 19 L12 22",
    )
    val Keyboard: ImageVector = lucideIcon(
        "XyKeyboard",
        "M10 8h.01",
        "M12 12h.01",
        "M14 8h.01",
        "M16 12h.01",
        "M18 8h.01",
        "M6 8h.01",
        "M7 16h10",
        "M8 12h.01",
        "M4 4 H20 A2 2 0 0 1 22 6 V18 A2 2 0 0 1 20 20 H4 A2 2 0 0 1 2 18 V6 A2 2 0 0 1 4 4 Z",
    )
    val Copy: ImageVector = lucideIcon(
        "XyCopy",
        "M10 8 H20 A2 2 0 0 1 22 10 V20 A2 2 0 0 1 20 22 H10 A2 2 0 0 1 8 20 V10 A2 2 0 0 1 10 8 Z",
        "M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2",
    )
    val MoreHorizontal: ImageVector = lucideIcon(
        "XyMoreHorizontal",
        "M11 12 A1 1 0 1 1 13 12 A1 1 0 1 1 11 12 Z",
        "M18 12 A1 1 0 1 1 20 12 A1 1 0 1 1 18 12 Z",
        "M4 12 A1 1 0 1 1 6 12 A1 1 0 1 1 4 12 Z",
    )
    val Square: ImageVector = lucideIcon(
        "XySquare",
        "M5 3 H19 A2 2 0 0 1 21 5 V19 A2 2 0 0 1 19 21 H5 A2 2 0 0 1 3 19 V5 A2 2 0 0 1 5 3 Z",
    )
    val Cpu: ImageVector = lucideIcon(
        "XyCpu",
        "M6 4 H18 A2 2 0 0 1 20 6 V18 A2 2 0 0 1 18 20 H6 A2 2 0 0 1 4 18 V6 A2 2 0 0 1 6 4 Z",
        "M10 9 H14 A1 1 0 0 1 15 10 V14 A1 1 0 0 1 14 15 H10 A1 1 0 0 1 9 14 V10 A1 1 0 0 1 10 9 Z",
        "M15 2v2",
        "M15 20v2",
        "M2 15h2",
        "M2 9h2",
        "M20 15h2",
        "M20 9h2",
        "M9 2v2",
        "M9 20v2",
    )
    val Laptop: ImageVector = lucideIcon(
        "XyLaptop",
        "M20 16V7a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v9m16 0H4m16 0 1.28 2.55a1 1 0 0 1-.9 1.45H3.62a1 1 0 0 1-.9-1.45L4 16",
    )
    val BookOpen: ImageVector = lucideIcon(
        "XyBookOpen",
        "M12 7v14",
        "M3 18a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h5a4 4 0 0 1 4 4 4 4 0 0 1 4-4h5a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1h-6a3 3 0 0 0-3 3 3 3 0 0 0-3-3z",
    )
    val List: ImageVector = lucideIcon(
        "XyList",
        "M3 12h.01",
        "M3 18h.01",
        "M3 6h.01",
        "M8 12h13",
        "M8 18h13",
        "M8 6h13",
    )
    val Settings: ImageVector = lucideIcon(
        "XySettings",
        "M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z",
        "M9 12 A3 3 0 1 1 15 12 A3 3 0 1 1 9 12 Z",
    )
    val Upload: ImageVector = lucideIcon(
        "XyUpload",
        "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4",
        "M17 8 L12 3 L7 8",
        "M12 3 L12 15",
    )
    val Volume2: ImageVector = lucideIcon(
        "XyVolume2",
        "M11 4.702a.705.705 0 0 0-1.203-.498L6.413 7.587A1.4 1.4 0 0 1 5.416 8H3a1 1 0 0 0-1 1v6a1 1 0 0 0 1 1h2.416a1.4 1.4 0 0 1 .997.413l3.383 3.384A.705.705 0 0 0 11 19.298z",
        "M16 9a5 5 0 0 1 0 6",
        "M19.364 18.364a9 9 0 0 0 0-12.728",
    )
    val Check: ImageVector = lucideIcon(
        "XyCheck",
        "M20 6 9 17l-5-5",
    )
    val X: ImageVector = lucideIcon(
        "XyX",
        "M18 6 6 18",
        "m6 6 12 12",
    )
    val Sun: ImageVector = lucideIcon(
        "XySun",
        "M8 12 A4 4 0 1 1 16 12 A4 4 0 1 1 8 12 Z",
        "M12 2v2",
        "M12 20v2",
        "m4.93 4.93 1.41 1.41",
        "m17.66 17.66 1.41 1.41",
        "M2 12h2",
        "M20 12h2",
        "m6.34 17.66-1.41 1.41",
        "m19.07 4.93-1.41 1.41",
    )
    val Moon: ImageVector = lucideIcon(
        "XyMoon",
        "M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z",
    )
    val Search: ImageVector = lucideIcon(
        "XySearch",
        "M3 11 A8 8 0 1 1 19 11 A8 8 0 1 1 3 11 Z",
        "m21 21-4.3-4.3",
    )
    val Folder: ImageVector = lucideIcon(
        "XyFolder",
        "M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z",
    )
    val FolderOpen: ImageVector = lucideIcon(
        "XyFolderOpen",
        "m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2",
    )
    val FileText: ImageVector = lucideIcon(
        "XyFileText",
        "M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z",
        "M14 2v4a2 2 0 0 0 2 2h4",
        "M10 9H8",
        "M16 13H8",
        "M16 17H8",
    )
    val ChevronRight: ImageVector = lucideIcon(
        "XyChevronRight",
        "m9 18 6-6-6-6",
    )
    val ChevronDown: ImageVector = lucideIcon(
        "XyChevronDown",
        "m6 9 6 6 6-6",
    )
    val Trash2: ImageVector = lucideIcon(
        "XyTrash2",
        "M3 6h18",
        "M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6",
        "M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2",
        "M10 11 L10 17",
        "M14 11 L14 17",
    )
    val RefreshCw: ImageVector = lucideIcon(
        "XyRefreshCw",
        "M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8",
        "M21 3v5h-5",
        "M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16",
        "M8 16H3v5",
    )
    val Sparkles: ImageVector = lucideIcon(
        "XySparkles",
        "M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z",
        "M20 3v4",
        "M22 5h-4",
        "M4 17v2",
        "M5 18H3",
    )
    val Activity: ImageVector = lucideIcon(
        "XyActivity",
        "M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2",
    )
    val Bell: ImageVector = lucideIcon(
        "XyBell",
        "M10.268 21a2 2 0 0 0 3.464 0",
        "M3.262 15.326A1 1 0 0 0 4 17h16a1 1 0 0 0 .74-1.673C19.41 13.956 18 12.499 18 8A6 6 0 0 0 6 8c0 4.499-1.411 5.956-2.738 7.326",
    )
    val Play: ImageVector = lucideIcon(
        "XyPlay",
        "M6 3 L20 12 L6 21 L6 3 Z",
    )
    val Pause: ImageVector = lucideIcon(
        "XyPause",
        "M15 4 H17 A1 1 0 0 1 18 5 V19 A1 1 0 0 1 17 20 H15 A1 1 0 0 1 14 19 V5 A1 1 0 0 1 15 4 Z",
        "M7 4 H9 A1 1 0 0 1 10 5 V19 A1 1 0 0 1 9 20 H7 A1 1 0 0 1 6 19 V5 A1 1 0 0 1 7 4 Z",
    )
    val SlidersHorizontal: ImageVector = lucideIcon(
        "XySlidersHorizontal",
        "M21 4 L14 4",
        "M10 4 L3 4",
        "M21 12 L12 12",
        "M8 12 L3 12",
        "M21 20 L16 20",
        "M12 20 L3 20",
        "M14 2 L14 6",
        "M8 10 L8 14",
        "M16 18 L16 22",
    )
    val MessageSquare: ImageVector = lucideIcon(
        "XyMessageSquare",
        "M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z",
    )
    val MessageSquarePlus: ImageVector = lucideIcon(
        "XyMessageSquarePlus",
        "M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z",
        "M12 7v6",
        "M9 10h6",
    )
    val Terminal: ImageVector = lucideIcon(
        "XyTerminal",
        "M4 17 L10 11 L4 5",
        "M12 19 L20 19",
    )
    val Wifi: ImageVector = lucideIcon(
        "XyWifi",
        "M12 20h.01",
        "M2 8.82a15 15 0 0 1 20 0",
        "M5 12.859a10 10 0 0 1 14 0",
        "M8.5 16.429a5 5 0 0 1 7 0",
    )
    val MonitorSmartphone: ImageVector = lucideIcon(
        "XyMonitorSmartphone",
        "M18 8V6a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h8",
        "M10 19v-3.96 3.15",
        "M7 19h5",
        "M18 12 H20 A2 2 0 0 1 22 14 V20 A2 2 0 0 1 20 22 H18 A2 2 0 0 1 16 20 V14 A2 2 0 0 1 18 12 Z",
    )
    val Monitor: ImageVector = lucideIcon(
        "XyMonitor",
        "M4 3 H20 A2 2 0 0 1 22 5 V15 A2 2 0 0 1 20 17 H4 A2 2 0 0 1 2 15 V5 A2 2 0 0 1 4 3 Z",
        "M8 21 L16 21",
        "M12 17 L12 21",
    )
    val Send: ImageVector = lucideIcon(
        "XySend",
        "M14.536 21.686a.5.5 0 0 0 .937-.024l6.5-19a.496.496 0 0 0-.635-.635l-19 6.5a.5.5 0 0 0-.024.937l7.93 3.18a2 2 0 0 1 1.112 1.11z",
        "m21.854 2.147-10.94 10.939",
    )
    val Bot: ImageVector = lucideIcon(
        "XyBot",
        "M12 8V4H8",
        "M6 8 H18 A2 2 0 0 1 20 10 V18 A2 2 0 0 1 18 20 H6 A2 2 0 0 1 4 18 V10 A2 2 0 0 1 6 8 Z",
        "M2 14h2",
        "M20 14h2",
        "M15 13v2",
        "M9 13v2",
    )
    val HardDrive: ImageVector = lucideIcon(
        "XyHardDrive",
        "M22 12 L2 12",
        "M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z",
        "M6 16 L6.01 16",
        "M10 16 L10.01 16",
    )
    val Gauge: ImageVector = lucideIcon(
        "XyGauge",
        "m12 14 4-4",
        "M3.34 19a10 10 0 1 1 17.32 0",
    )
    val Palette: ImageVector = lucideIcon(
        "XyPalette",
        "M13 6.5 A0.5 0.5 0 1 1 14 6.5 A0.5 0.5 0 1 1 13 6.5 Z",
        "M17 10.5 A0.5 0.5 0 1 1 18 10.5 A0.5 0.5 0 1 1 17 10.5 Z",
        "M8 7.5 A0.5 0.5 0 1 1 9 7.5 A0.5 0.5 0 1 1 8 7.5 Z",
        "M6 12.5 A0.5 0.5 0 1 1 7 12.5 A0.5 0.5 0 1 1 6 12.5 Z",
        "M12 2C6.5 2 2 6.5 2 12s4.5 10 10 10c.926 0 1.648-.746 1.648-1.688 0-.437-.18-.835-.437-1.125-.29-.289-.438-.652-.438-1.125a1.64 1.64 0 0 1 1.668-1.668h1.996c3.051 0 5.555-2.503 5.555-5.554C21.965 6.012 17.461 2 12 2z",
    )
    val ShieldAlert: ImageVector = lucideIcon(
        "XyShieldAlert",
        "M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z",
        "M12 8v4",
        "M12 16h.01",
    )
    val CloudSun: ImageVector = lucideIcon(
        "XyCloudSun",
        "M12 2v2",
        "m4.93 4.93 1.41 1.41",
        "M20 12h2",
        "m19.07 4.93-1.41 1.41",
        "M15.947 12.65a4 4 0 0 0-5.925-4.128",
        "M13 22H7a5 5 0 1 1 4.9-6H13a3 3 0 0 1 0 6Z",
    )
    val FolderKanban: ImageVector = lucideIcon(
        "XyFolderKanban",
        "M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.93a2 2 0 0 1-1.66-.9l-.82-1.2A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13c0 1.1.9 2 2 2Z",
        "M8 10v4",
        "M12 10v2",
        "M16 10v6",
    )
    val AudioWaveform: ImageVector = lucideIcon(
        "XyAudioWaveform",
        "M2 13a2 2 0 0 0 2-2V7a2 2 0 0 1 4 0v13a2 2 0 0 0 4 0V4a2 2 0 0 1 4 0v13a2 2 0 0 0 4 0v-4a2 2 0 0 1 2-2",
    )
    val Link2: ImageVector = lucideIcon(
        "XyLink2",
        "M9 17H7A5 5 0 0 1 7 7h2",
        "M15 7h2a5 5 0 1 1 0 10h-2",
        "M8 12 L16 12",
    )
    val Clock3: ImageVector = lucideIcon(
        "XyClock3",
        "M2 12 A10 10 0 1 1 22 12 A10 10 0 1 1 2 12 Z",
        "M12 6 L12 12 L16.5 12",
    )
    val Globe: ImageVector = lucideIcon(
        "XyGlobe",
        "M2 12 A10 10 0 1 1 22 12 A10 10 0 1 1 2 12 Z",
        "M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20",
        "M2 12h20",
    )
    val Wrench: ImageVector = lucideIcon(
        "XyWrench",
        "M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z",
    )
    val GitBranch: ImageVector = lucideIcon(
        "XyGitBranch",
        "M6 3 L6 15",
        "M15 6 A3 3 0 1 1 21 6 A3 3 0 1 1 15 6 Z",
        "M3 18 A3 3 0 1 1 9 18 A3 3 0 1 1 3 18 Z",
        "M18 9a9 9 0 0 1-9 9",
    )
    val NotebookPen: ImageVector = lucideIcon(
        "XyNotebookPen",
        "M13.4 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-7.4",
        "M2 6h4",
        "M2 10h4",
        "M2 14h4",
        "M2 18h4",
        "M21.378 5.626a1 1 0 1 0-3.004-3.004l-5.01 5.012a2 2 0 0 0-.506.854l-.837 2.87a.5.5 0 0 0 .62.62l2.87-.837a2 2 0 0 0 .854-.506z",
    )
    val CircuitBoard: ImageVector = lucideIcon(
        "XyCircuitBoard",
        "M5 3 H19 A2 2 0 0 1 21 5 V19 A2 2 0 0 1 19 21 H5 A2 2 0 0 1 3 19 V5 A2 2 0 0 1 5 3 Z",
        "M11 9h4a2 2 0 0 0 2-2V3",
        "M7 9 A2 2 0 1 1 11 9 A2 2 0 1 1 7 9 Z",
        "M7 21v-4a2 2 0 0 1 2-2h4",
        "M13 15 A2 2 0 1 1 17 15 A2 2 0 1 1 13 15 Z",
    )

    /** 小圆全端统一品牌单色剪影（圆润猫猫头 + 镂空大胶囊眼，纯透明无底板）。 */
    val XiaoyuanBrand: ImageVector = ImageVector.Builder(
        name = "XiaoyuanBrand",
        defaultWidth = 64.dp,
        defaultHeight = 64.dp,
        viewportWidth = 64f,
        viewportHeight = 64f,
    ).apply {
        addPath(
            pathData = PathParser().parsePathString(
                "M13.5 13.0 " +
                    "C16.2 11.4 19.6 13.6 24.0 18.6 " +
                    "C26.5 18.0 29.2 17.7 32.0 17.7 " +
                    "C34.8 17.7 37.5 18.0 40.0 18.6 " +
                    "C44.4 13.6 47.8 11.4 50.5 13.0 " +
                    "C53.2 14.6 54.4 19.4 54.4 27.6 " +
                    "L54.4 37.2 " +
                    "C54.4 48.2 46.8 54.2 32.0 54.2 " +
                    "C17.2 54.2 9.6 48.2 9.6 37.2 " +
                    "L9.6 27.6 " +
                    "C9.6 19.4 10.8 14.6 13.5 13.0 Z " +
                    "M23.3 29.2 " +
                    "A4.1 4.1 0 0 1 27.4 33.3 " +
                    "L27.4 39.1 " +
                    "A4.1 4.1 0 0 1 23.3 43.2 " +
                    "A4.1 4.1 0 0 1 19.2 39.1 " +
                    "L19.2 33.3 " +
                    "A4.1 4.1 0 0 1 23.3 29.2 Z " +
                    "M40.7 29.2 " +
                    "A4.1 4.1 0 0 1 44.8 33.3 " +
                    "L44.8 39.1 " +
                    "A4.1 4.1 0 0 1 40.7 43.2 " +
                    "A4.1 4.1 0 0 1 36.6 39.1 " +
                    "L36.6 33.3 " +
                    "A4.1 4.1 0 0 1 40.7 29.2 Z",
            ).toNodes(),
            pathFillType = PathFillType.EvenOdd,
            fill = SolidColor(Color.Black),
        )
    }.build()
}

private fun lucideIcon(name: String, vararg pathData: String): ImageVector {
    val builder = ImageVector.Builder(
        name = name,
        defaultWidth = 24.dp,
        defaultHeight = 24.dp,
        viewportWidth = 24f,
        viewportHeight = 24f,
    )
    pathData.forEach { d ->
        builder.addPath(
            pathData = PathParser().parsePathString(d).toNodes(),
            fill = null,
            stroke = SolidColor(Color.Black),
            strokeLineWidth = 2f,
            strokeLineCap = StrokeCap.Round,
            strokeLineJoin = StrokeJoin.Round,
        )
    }
    return builder.build()
}
