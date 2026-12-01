import os
os.chdir(os.path.expanduser("~/src/lomiri-notifications"))


def sub(path, old, new, count=1):
    s = open(path).read()
    assert s.count(old) == count, (path, old, s.count(old))
    s = s.replace(old, new)
    open(path, "w").write(s)


h = "include/NotificationServer.h"
sub(h, """    QSharedPointer<Notification> buildNotification(NotificationID id, const QVariantMap &hints);
    NotificationModel &model;""", """    QSharedPointer<Notification> buildNotification(NotificationID id, const QVariantMap &hints);
    AppNotificationPolicy::Settings appSettings(const QString &clientId, const QVariantMap &hints);
    NotificationModel &model;""")
sub(h, """    QDBusServiceWatcher m_watcher;
};""", """    QDBusServiceWatcher m_watcher;
    AppNotificationPolicy m_policy;
    // Sender (and desktop-entry hint) -> app, as long as the sender is connected.
    QHash<QString, AppNotificationPolicy::Identity> m_identities;
};""")
s = open(h).read()
# include after the other includes
first_class = s.index("class NotificationServer")
inc = '#include "AppNotificationPolicy.h"\n#include <QHash>\n\n'
s = s[:first_class] + inc + s[first_class:]
open(h, "w").write(s)

c = "src/NotificationServer.cpp"
sub(c, """void NotificationServer::serviceUnregistered(const QString &clientId) {
    m_watcher.removeWatchedService(clientId);""", """void NotificationServer::serviceUnregistered(const QString &clientId) {
    m_watcher.removeWatchedService(clientId);
    for (auto it = m_identities.begin(); it != m_identities.end();) {
        if (it.key().startsWith(clientId + QLatin1Char('\\n')))
            it = m_identities.erase(it);
        else
            ++it;
    }""")
sub(c, """unsigned int NotificationServer::Notify(const QString &app_name, uint replaces_id,""", """AppNotificationPolicy::Settings NotificationServer::appSettings(const QString &clientId, const QVariantMap &hints) {
    const QString desktopEntry = hints.value(QStringLiteral(DESKTOP_ENTRY_HINT)).toString();
    const QString key = clientId + QLatin1Char('\\n') + desktopEntry;
    auto it = m_identities.constFind(key);
    AppNotificationPolicy::Identity identity;
    if (it != m_identities.constEnd()) {
        identity = it.value();
    } else {
        uint pid = 0;
        if (m_connection.interface()) {
            QDBusReply<uint> reply = m_connection.interface()->servicePid(clientId);
            if (reply.isValid())
                pid = reply.value();
        }
        identity = m_policy.identifyPid(pid, desktopEntry);
        m_identities.insert(key, identity);
        // Forget it when the sender goes.
        m_watcher.addWatchedService(clientId);
    }
    return m_policy.settingsFor(identity);
}

unsigned int NotificationServer::Notify(const QString &app_name, uint replaces_id,""")
sub(c, """    QSharedPointer<Notification> notification;
    if (replaces_id != 0) {""", """    // The user's settings for the app that sent it (System Settings, app
    // permissions): turned off, or no bubbles (the only way the shell shows
    // these), the notification is accepted and closed at once, never shown;
    // without sounds it is shown silent.
    if (calledFromDBus() && replaces_id == 0) {
        const AppNotificationPolicy::Settings settings = appSettings(clientId, hints);
        if (!settings.enabled || !settings.bubbles) {
            incrementCounter();
            while (model.hasNotification(idCounter)) {
                incrementCounter();
            }
            const unsigned int id = idCounter;
            QMetaObject::invokeMethod(this, [this, id]() { Q_EMIT NotificationClosed(id, 2); },
                                      Qt::QueuedConnection);
            return id;
        }
        if (!settings.sounds) {
            hints.insert(QStringLiteral(SUPPRESS_SOUND_HINT), QStringLiteral("true"));
        }
    }

    QSharedPointer<Notification> notification;
    if (replaces_id != 0) {""")

cm = "src/CMakeLists.txt"
sub(cm, """NotificationClient.cpp
../include/NotificationClient.h
""", """NotificationClient.cpp
../include/NotificationClient.h
AppNotificationPolicy.cpp
../include/AppNotificationPolicy.h
""")
