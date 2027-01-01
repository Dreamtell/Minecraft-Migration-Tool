import QtQuick

Rectangle {
    id: root
    property bool moving: false
    signal pulse()
    FrameAnimation { running: root.moving; onTriggered: root.pulse() }
    property color background: "transparent"
    property string wallpaper: ""
    property int pitch: 78
    readonly property real dpr: Screen.devicePixelRatio
    property int slotsCount: 0
    property int rowsCount: 0
    property real offset: 0
    property real intro: 1
    property var sources: ({})
    color: background
    Image {
        anchors.fill: parent
        source: root.wallpaper
        smooth: false
        cache: false
    }
    // 环形复用图像槽位。整行跨出视口时只有新进入的行需要上传纹理。
    Repeater {
        model: root.slotsCount
        Image {
            required property int index
            // 行索引跟随 QListView 的整数滚动条，行本身保留小数位移。
            readonly property int first: Math.floor(Math.round(root.offset) / root.pitch)
            readonly property int row: first + (index - first % root.slotsCount + root.slotsCount) % root.slotsCount
            readonly property string serial: root.sources[row] || ""
            readonly property real remaining: row >= 10 || root.intro >= 1 ? 0
                : Math.pow(1 - Math.min(1, Math.max(0, (root.intro - row * .03) / .73)), 3)
            // 125% 下 78 逻辑像素的行纹理有 98 个像素。按纹理原尺寸显示，
            // 避免压成 97.5 像素导致下沿变淡。运动结束才对齐行顶，滚动保留亚像素。
            readonly property real topY: row * root.pitch - root.offset + 4 * remaining
            x: 14 * remaining
            smooth: root.moving || remaining > 0
            y: smooth ? topY : Math.round(topY * root.dpr) / root.dpr
            opacity: 1 - .62 * remaining
            width: Math.round(root.width * root.dpr) / root.dpr
            height: Math.round(root.pitch * root.dpr) / root.dpr
            visible: row < root.rowsCount
            cache: false
            source: serial ? "image://rows/" + serial : ""
        }
    }
}
