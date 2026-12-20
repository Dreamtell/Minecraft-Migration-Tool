import QtQuick

Rectangle {
    id: root
    required property var cards
    required property var colors
    required property var monitor
    readonly property real refreshHz: monitor ? monitor.refreshRate : 60
    required property int pitch
    required property int wheelStep
    readonly property real offset: list.contentY - list.originY
    readonly property color ink: colors.fg
    readonly property color accent: colors.card_sel_bar
    property var detail: null
    property int detailIndex: -1
    Connections {
        target: root.cards
        function onDataChanged(first, last, roles) {
            if (root.expanded && first.row <= root.detailIndex && last.row >= root.detailIndex)
                root.detail = root.cards.details(root.detailIndex)
        }
    }
    property bool expanded: false
    color: colors.bg
    focus: true

    component LabelText: Text {
        color: root.ink
        textFormat: Text.PlainText
        font.family: "Microsoft YaHei"
        font.pixelSize: 13
        elide: Text.ElideRight
        verticalAlignment: Text.AlignVCenter
    }

    // 单格速度在 14ms 内升到峰值，匀速后对称收尾。相邻输入相隔 70ms 时
    // 前一格的减速和后一格的加速正好互补，保持原来的连滚速度。
    function wheelProgress(seconds) {
        const ramp = 0.014
        const stride = 0.070
        if (seconds < ramp) return seconds * seconds / (2 * ramp * stride)
        if (seconds < stride) return (seconds - ramp / 2) / stride
        const left = Math.max(0, stride + ramp - seconds)
        return 1 - left * left / (2 * ramp * stride)
    }

    function openCard(data, index) {
        detailIndex = index
        list.stopWheel()
        detail = data
        expanded = true
        root.forceActiveFocus()
    }
    Shortcut {
        sequence: "Escape"
        enabled: root.expanded
        onActivated: root.expanded = false
    }

    Item {
        anchors.fill: parent
        enabled: !root.expanded
        opacity: 1 - panel.opacity
        visible: opacity > 0
        LabelText {
            x: 18; height: 62
            text: "模组卡片"
            font.bold: true
            font.pixelSize: 20
        }
        LabelText {
            x: 122; height: 62
            text: list.count + " 项   ·   选中 " + root.cards.selected
            opacity: 0.7
        }
        Rectangle {
            anchors.right: parent.right
            anchors.rightMargin: 18
            y: 14; width: Math.min(320, parent.width * 0.43); height: 34
            radius: 9; color: root.colors.entry_bg
            border.color: search.activeFocus ? root.accent : Qt.alpha(root.ink, 0.12)
            LabelText {
                x: 12; height: parent.height; text: "搜索文件名"
                visible: !search.text && !search.preeditText
                opacity: 0.55
            }
            TextInput {
                id: search
                objectName: "search"
                anchors.fill: parent
                anchors.leftMargin: 12; anchors.rightMargin: 12
                color: root.ink
                verticalAlignment: TextInput.AlignVCenter
                selectByMouse: true
                clip: true
                onTextChanged: {
                    list.stopWheel()
                    root.cards.search(text)
                    list.positionViewAtBeginning()
                }
            }
        }
        LabelText {
            anchors.centerIn: parent
            text: "没有匹配的模组"
            visible: list.count === 0
        }
        ListView {
            id: list
            objectName: "list"
            x: 12; y: 62; width: parent.width - 24; height: parent.height - 72
            clip: true
            reuseItems: true
            cacheBuffer: root.pitch * 5
            boundsBehavior: Flickable.StopAtBounds
            pixelAligned: false
            model: root.cards
            currentIndex: -1
            Rectangle {
                x: list.width - 7; width: 5; radius: 3; z: 1
                height: Math.max(26, list.height * list.visibleArea.heightRatio)
                y: root.offset / Math.max(1, list.contentHeight - list.height) * (list.height - height)
                color: Qt.alpha(root.accent, 0.65)
                visible: list.contentHeight > list.height
                MouseArea {
                    anchors.fill: parent; anchors.margins: -4
                    property real grabY
                    property real startOffset
                    onPressed: e => {
                        list.stopWheel()
                        grabY = mapToItem(list, e.x, e.y).y
                        startOffset = root.offset
                    }
                    onPositionChanged: e => {
                        if (!pressed) return
                        const dy = mapToItem(list, e.x, e.y).y - grabY
                        const ratio = (list.contentHeight - list.height) / (list.height - parent.height)
                        list.advance(startOffset + dy * ratio - root.offset)
                    }
                }
            }

            // 相邻两格的缓动叠加，避免每次输入重新起步。位移只由经过时间决定。
            property var pulses: []
            function stopWheel() {
                pulses = []
                clock.running = false
                cancelFlick()
            }
            function advance(delta) {
                const last = originY + Math.max(0, contentHeight - height)
                contentY = Math.max(originY, Math.min(last, contentY + delta))
                if (contentY === originY || contentY === last)
                    stopWheel()
            }
            onDragStarted: stopWheel()
            WheelHandler {
                acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
                target: null
                onWheel: event => {
                    event.accepted = true
                    if (event.pixelDelta.y) {
                        list.stopWheel()
                        list.advance(-event.pixelDelta.y)
                    } else if (event.angleDelta.y) {
                        const delta = -event.angleDelta.y * root.wheelStep / 120
                        if (list.pulses.length && list.pulses[0].distance * delta < 0)
                            list.stopWheel()
                        list.cancelFlick()
                        // 起步时先兑现一小段位移，后续动画从同一进度接上。
                        // 同帧多格和连续输入不重复预移，避免位移叠加造成跳动。
                        const lead = list.pulses.length ? 0 : Math.min(0.0118, 1.75 / (root.refreshHz || 60))
                        const progress = root.wheelProgress(lead)
                        const first = Math.sign(delta) * Math.min(Math.abs(delta), root.wheelStep)
                        list.pulses.push({ distance: first, age: lead, progress: progress })
                        if (delta !== first)
                            list.pulses.push({ distance: delta - first, age: 0, progress: 0 })
                        clock.running = true
                        if (progress) list.advance(first * progress)
                    }
                }
            }
            FrameAnimation {
                id: clock
                property real residual: 0
                onRunningChanged: residual = 0
                onTriggered: {
                    // 用屏幕周期平滑每帧计时误差，慢帧剩余时间分摊到后续帧。
                    const period = 1 / (root.refreshHz || 60)
                    residual = Math.min(3 * period, residual + frameTime - period)
                    const correction = Math.max(-0.25 * period, Math.min(0.35 * period, residual / 6))
                    residual -= correction
                    const elapsed = period + correction
                    let delta = 0
                    for (let i = list.pulses.length - 1; i >= 0; --i) {
                        const pulse = list.pulses[i]
                        pulse.age += elapsed
                        const progress = root.wheelProgress(pulse.age)
                        delta += (progress - pulse.progress) * pulse.distance
                        pulse.progress = progress
                        if (progress >= 1) list.pulses.splice(i, 1)
                    }
                    list.advance(delta)
                    if (!list.pulses.length) running = false
                }
            }

            delegate: Item {
                id: row
                required property int index
                required property var card
                width: list.width - 10; height: root.pitch
                property bool pooled: false
                ListView.onPooled: pooled = true
                ListView.onReused: pooled = false
                readonly property bool hot: !pooled && mouse.containsMouse && !clock.running
                Rectangle {
                    x: 5; y: 6; width: parent.width - 10; height: parent.height - 8
                    radius: 12; color: row.hot ? "#22000000" : "#10000000"
                }
                Rectangle {
                    x: 5; y: row.hot ? 2 : 4
                    width: parent.width - 10; height: parent.height - 8
                    radius: 12
                    color: row.card.checked ? root.colors.card_sel_bg :
                           row.hot ? Qt.tint(root.colors.entry_bg, Qt.alpha(root.accent, 0.07)) : root.colors.entry_bg
                    border.color: row.card.checked || row.hot ? root.accent : Qt.alpha(root.ink, 0.1)
                    border.width: row.card.checked ? 2 : 1
                    Behavior on y { enabled: !row.pooled; NumberAnimation { duration: 110 } }
                    Image {
                        x: 13; y: 11; width: 48; height: 48
                        source: row.card.icon
                        sourceSize: Qt.size(96, 96)
                        asynchronous: true
                        scale: row.hot ? 1.08 : 1
                        Behavior on scale { enabled: !row.pooled; NumberAnimation { duration: 120 } }
                        Rectangle {
                            x: 34; y: 34; width: 20; height: 20; radius: 10
                            visible: row.card.checked
                            color: root.accent
                            LabelText { anchors.centerIn: parent; text: "✓"; color: "white"; font.bold: true }
                        }
                    }
                    LabelText {
                        id: title
                        x: 75; y: 9; height: 24
                        width: Math.min(implicitWidth, parent.width * 0.44)
                        text: row.card.title
                        font.pixelSize: 15; font.bold: true
                    }
                    LabelText {
                        x: title.x + title.width + 12; y: 9; height: 24
                        width: Math.max(0, version.x - x - 12)
                        text: row.card.file === title.text ? "" : row.card.file
                        opacity: 0.67
                    }
                    LabelText {
                        id: version
                        anchors.right: parent.right; anchors.rightMargin: 18
                        y: 9; height: 24; width: Math.min(implicitWidth, parent.width * 0.2)
                        text: row.hot ? "右键查看详情" : row.card.version
                        color: row.hot ? root.accent : Qt.alpha(root.ink, 0.7)
                    }
                    Row {
                        id: chips
                        x: 75; y: 37; spacing: 6
                        Repeater {
                            model: [row.card.status.replace("✅ ", "")].concat(row.card.tags)
                            Rectangle {
                                required property string modelData
                                required property int index
                                width: Math.min(90, label.implicitWidth + 16); height: 21; radius: 6
                                color: Qt.alpha(index === 0 ? "#38ad80" : root.accent, 0.18)
                                LabelText {
                                    id: label
                                    anchors.centerIn: parent
                                    width: parent.width - 14; horizontalAlignment: Text.AlignHCenter
                                    text: parent.modelData; font.pixelSize: 12
                                }
                            }
                        }
                    }
                    LabelText {
                        x: chips.x + chips.width + 10; y: 37; height: 21
                        width: Math.max(0, parent.width - x - 16)
                        text: row.card.description; opacity: 0.7
                    }
                }
                MouseArea {
                    id: mouse
                    anchors.fill: parent
                    hoverEnabled: true
                    acceptedButtons: Qt.LeftButton | Qt.RightButton
                    onClicked: e => {
                        if (e.button === Qt.RightButton) root.openCard(row.card, row.index)
                        else root.cards.toggle(row.index)
                    }
                    onDoubleClicked: e => {
                        if (e.button === Qt.LeftButton) {
                            root.cards.toggle(row.index)
                            root.openCard(row.card, row.index)
                        }
                    }
                }
            }
        }
    }
    Item {
        id: panel
        width: root.width - 64; height: root.height - 64; y: 32
        x: 32 + (1 - opacity) * 40
        opacity: root.expanded ? 1 : 0
        enabled: root.expanded
        visible: opacity > 0
        Behavior on opacity { NumberAnimation { duration: 210; easing.type: Easing.InOutCubic } }
        LabelText {
            text: "‹  返回清单"; color: root.accent; height: 36; font.bold: true
            MouseArea { anchors.fill: parent; onClicked: root.expanded = false }
        }
        Image {
            y: 60; width: 72; height: 72
            source: root.detail ? root.detail.icon : ""
            sourceSize: Qt.size(144, 144)
        }
        LabelText {
            x: 94; y: 64; width: parent.width - x; font.pixelSize: 22; font.bold: true
            text: root.detail ? root.detail.title : ""
        }
        LabelText {
            x: 94; y: 104; width: parent.width - x
            text: root.detail ? [root.detail.version].concat(root.detail.tags).join("   ·   ") : ""
        }
        Flickable {
            y: 156; width: parent.width; height: parent.height - y
            contentHeight: body.implicitHeight; clip: true
            LabelText {
                id: body
                width: panel.width; wrapMode: Text.Wrap; lineHeight: 1.5
                text: root.detail ? root.detail.path + "\n\n" + root.detail.description : ""
            }
        }
    }
}
