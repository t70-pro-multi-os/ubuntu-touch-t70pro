import QtQuick 2.12
import Lomiri.Components 1.3
import T70.Apps 1.0

// One page per process (qmlscene -platform offscreen). The root is no item,
// so there is no window and nothing is drawn (software rendering offscreen
// crashes); the page is created without a parent, its bindings and
// backends work as in System Settings. Prints the page's items, runs its
// check, then quits. Prints no text of the pages marked private (SIM names
// and numbers, device addresses).
QtObject {
    id: main

    // What System Settings gives its pages.
    property bool isSnap: false
    property bool showAllUI: false
    readonly property string pageUrl: "qml-plugins/app-permissions/AppPage.qml"
    readonly property bool privateTexts: false
    property var page: null

    property list<QtObject> parts: [
        Item {
            id: pageStack
            function addPageToNextColumn(source, page, props) { console.log("T70TEST push " + page) }
            function removePages(page) { console.log("T70TEST removePages") }
        },
        QtObject {
            id: pluginManager
            function getByName(name) { return null }
        },
        AppPermissions { id: apps },
        Timer {
            id: start
            interval: 200
            running: true
            onTriggered: {
                var props = main.chooseApp();
                var c = Qt.createComponent(Qt.resolvedUrl(main.pageUrl));
                if (c.status !== Component.Ready) {
                    console.log("T70TEST FAIL " + main.pageUrl + ": " + c.errorString());
                    Qt.quit();
                    return;
                }
                main.page = c.createObject(null, props);
                if (!main.page) {
                    console.log("T70TEST FAIL create " + main.pageUrl);
                    Qt.quit();
                    return;
                }
                main.page.width = units.gu(60);
                main.page.height = units.gu(110);
                console.log("T70TEST OK created " + main.pageUrl);
                settle.start();
            }
        },
        // Backends answer asynchronously (PulseAudio, ofono, snapd).
        Timer {
            id: settle
            interval: 2500
            onTriggered: {
                main.dump(main.page, 0);
                main.check(main.page);
                console.log("T70TEST DONE");
                Qt.quit();
            }
        }
    ]

    function dump(item, depth) {
        if (!item || depth > 40)
            return;
        var name = item.objectName ? item.objectName : "";
        var text = "";
        if (!privateTexts && item.text !== undefined && typeof item.text === "string" && item.text !== "")
            text = item.text;
        if (name !== "" || text !== "") {
            var line = "T70ITEM " + (item.visible ? "" : "(hidden) ") + name;
            if (text !== "")
                line += " \"" + text + "\"";
            if (!privateTexts && item.value !== undefined && typeof item.value === "string" && item.value !== "")
                line += " = " + item.value;
            if (item.checked !== undefined && typeof item.checked === "boolean")
                line += " checked=" + item.checked;
            console.log(line);
        }
        var kids = item.children;
        for (var i = 0; kids && i < kids.length; i++)
            dump(kids[i], depth + 1);
        if (item.contentItem && item.contentItem !== item && item.contentItem.parent === item)
            dump(item.contentItem, depth + 1);
    }


    function chooseApp(kind) {
        kind = kind || "click";
        var best = null, bestCount = -1;
        for (var i = 0; i < apps.apps.length; i++) {
            var a = apps.apps[i];
            if (a.kind !== kind) continue;
            var n = apps.requested(a.id).length;
            if (n > bestCount) { best = a; bestCount = n; }
        }
        return { app: best, backend: apps };
    }


    function check(p) {

        function find(item, name) {
            if (!item) return null;
            if (item.objectName === name) return item;
            var kids = item.children;
            for (var i = 0; kids && i < kids.length; i++) {
                var r = find(kids[i], name);
                if (r) return r;
            }
            if (item.contentItem && item.contentItem !== item && item.contentItem.parent === item)
                return find(item.contentItem, name);
            return null;
        }

        var app = p.app;
        console.log("T70CHECK app " + app.kind + " " + app.id);
        var req = apps.requested(app.id);
        console.log("T70CHECK requested " + req.length + ": " + req.map(function (e) {
            return e.kind + ":" + e.name + "=" + e.state + (e.changeable ? "" : "(ro)") }).join(", "));
        var n = apps.notifications(app.id);
        console.log("T70CHECK notifications " + JSON.stringify(n));
        var rows = 0;
        for (var i = 0; i < 200; i++) if (find(p, "requested_" + i)) rows++;
        console.log("T70CHECK requested rows=" + rows);

    }
}
