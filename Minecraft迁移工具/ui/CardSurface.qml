import QtQuick

Rectangle {
    id: root
    property bool moving: false
    signal pulse()
    FrameAnimation { running: root.moving; onTriggered: root.pulse() }
    property color background: "transparent"
    property int pitch: 78
    property int slotsCount: 0
    property int rowsCount: 0
    property real offset: 0
    property real intro: 1
    property var sources: ({})
    color: background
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
                : Math.pow(1 - Math.min(1, Math.max(0, (root.intro - row * .04) / .64)), 3)
            y: row * root.pitch - root.offset + 5 * remaining
            opacity: 1 - .82 * remaining
            width: root.width
            height: root.pitch
            visible: row < root.rowsCount
            cache: false
            source: serial ? "image://rows/" + serial : ""
        }
    }
}
