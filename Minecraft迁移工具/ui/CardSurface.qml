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
    property int offset: 0
    property var sources: ({})
    color: background
    // 环形复用图像槽位。整行跨出视口时只有新进入的行需要上传纹理。
    Repeater {
        model: root.slotsCount
        Image {
            required property int index
            readonly property int first: Math.floor(root.offset / root.pitch)
            readonly property int row: first + (index - first % root.slotsCount + root.slotsCount) % root.slotsCount
            readonly property string serial: root.sources[row] || ""
            y: row * root.pitch - root.offset
            width: root.width
            height: root.pitch
            visible: row < root.rowsCount
            cache: false
            source: serial ? "image://rows/" + serial : ""
        }
    }
}
