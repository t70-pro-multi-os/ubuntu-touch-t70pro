"""Writes runner_<name>.qml for each page check from runner.qml.in."""
import os

here = os.path.dirname(os.path.abspath(__file__))
template = open(os.path.join(here, "runner.qml.in")).read()

FIND = """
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
"""

pages = {
    "sound": dict(
        page="qml-plugins/sound/PageComponent.qml",
        imports="import Lomiri.SystemSettings.Sound 1.0",
        objects="PulseSound { id: pulseCheck }",
        props="{}", settle=4000, private="false",
        check="""
        console.log("T70CHECK pulse ready=" + pulseCheck.ready + " steps=" + pulseCheck.steps
                    + " appVolumesKept=" + pulseCheck.appVolumesKept);
        for (var i = 0; i < pulseCheck.outputs.length; i++) {
            var o = pulseCheck.outputs[i];
            console.log("T70CHECK output kind=" + o.kind + " description=" + o.description
                        + (o.id === pulseCheck.activeOutput ? " (active)" : ""));
        }
        ["multimedia", "phone", "alert", "alarm", "event"].forEach(function (r) {
            console.log("T70CHECK role " + r + " step=" + pulseCheck.roleVolume(r));
        });
        console.log("T70CHECK app streams=" + pulseCheck.apps.count);
        var rep = find(p, "appVolumesRepeater");
        console.log("T70CHECK mixer rows=" + (rep ? rep.count : "no repeater"));
        var roles = find(p, "roleVolumes");
        console.log("T70CHECK role rows=" + (roles ? roles.count : "none"));
"""),
    "developer": dict(
        page="qml-plugins/developer/PageComponent.qml",
        imports="import Lomiri.SystemSettings.Developer 1.0",
        objects="DeveloperOptions { id: devCheck }",
        props="{}", settle=1500, private="false",
        check="""
        console.log("T70CHECK kernelMessagesInLog=" + devCheck.kernelMessagesInLog + " busy=" + devCheck.busy);
"""),
    "about": dict(
        page="qml-plugins/about/PageComponent.qml",
        imports="", objects="", props="{}", settle=2000, private="true",
        check="""
        var b = find(p, "buildNumberItem");
        console.log("T70CHECK buildNumberItem " + (b ? ("visible=" + b.visible + " text=" + b.text + " value=" + b.value) : "missing"));
        console.log("T70CHECK devmodeItem " + (find(p, "devmodeItem") ? "still there" : "gone"));
"""),
    "apppage": dict(
        page="qml-plugins/app-permissions/AppPage.qml",
        imports="import T70.Apps 1.0",
        objects="AppPermissions { id: apps }",
        props="main.chooseApp()", settle=2500, private="false",
        check="""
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
"""),
    "apppage_snap": dict(
        page="qml-plugins/app-permissions/AppPage.qml",
        imports="import T70.Apps 1.0",
        objects="AppPermissions { id: apps }",
        props="main.chooseApp(\"snap\")", settle=3000, private="false",
        check="""
        var app = p.app;
        console.log("T70CHECK app " + app.kind + " " + app.id);
        var req = apps.requested(app.id);
        console.log("T70CHECK requested " + req.length + ": " + req.map(function (e) {
            return e.kind + ":" + e.name + "=" + e.state }).join(", "));
        console.log("T70CHECK notifications " + JSON.stringify(apps.notifications(app.id)));
"""),
    "applist": dict(
        page="qml-plugins/app-permissions/PageComponent.qml",
        imports="", objects="", props="{}", settle=2500, private="false",
        check=""),
    "cellular": dict(
        page="qml-plugins/cellular/PageComponent.qml",
        imports="", objects="", props="{}", settle=5000, private="true",
        check="""
        console.log("T70CHECK cellular state=" + p.state + " sims loaded=" + p.simsLoaded);
        var l = find(p, "callsLoader");
        console.log("T70CHECK callsLoader " + (l ? ("active=" + l.active + " status=" + l.status) : "missing"));
        var s = find(p, "callsSection");
        if (s) {
            console.log("T70CHECK callsSection visible=" + s.visible + " sims=" + s.sims.length + " present=" + s.presentCount);
            ["callWaitSim", "callFwdSim", "simServicesSim"].forEach(function (n) {
                for (var i = 0; i < 2; i++) {
                    var it = find(s, n + i);
                    if (it) console.log("T70CHECK " + n + i + " visible=" + it.visible + " enabled=" + it.enabled);
                }
            });
        }
"""),
}

CHOOSE = """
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
"""

for name, c in pages.items():
    text = template
    text = text.replace("@IMPORTS@", c["imports"])
    text = text.replace("@PAGE@", c["page"])
    text = text.replace("@PRIVATE@", c["private"])
    text = text.replace("@PROPS@", c["props"])
    text = text.replace("@SETTLE@", str(c["settle"]))
    text = text.replace("@CHECK@", FIND + c["check"])
    text = text.replace("@OBJECTS@", (c["objects"] + ",") if c["objects"] else "")
    text = text.replace("@CHOOSE@", CHOOSE)
    open(os.path.join(here, "runner_%s.qml" % name), "w").write(text)
print("written", ", ".join(sorted(pages)))
