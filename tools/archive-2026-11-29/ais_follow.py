import sys

root = sys.argv[1]
p = root + "/src/volume-control-pulse.vala"
s = open(p).read()


def rep(old, new):
    global s
    assert s.count(old) == 1, old[:200]
    s = s.replace(old, new, 1)


rep("""    private uint _phone_volume_steps = 0;
""", """    private uint _phone_volume_steps = 0;

    /* Streams outside Ubuntu Touch's four roles follow them, as Android maps
     * every audio usage to one of its volume streams: event sounds (a
     * browser's notification sound through libcanberra) follow alert, the
     * other freedesktop roles and streams with no role at all (Firefox's
     * audio, SDL games, X11 apps) follow multimedia. module-stream-restore
     * keeps the volume of a stream with a role by the role and of one
     * without by its app: the derived role entries mirror their base role,
     * the app entries the multimedia volume, so a new stream starts at the
     * right volume. An app's own volume (app-volumes, set in Settings >
     * Sound) scales the volume its streams follow. */
    private const string[] _derived_alert_roles = {"event"};
    private const string[] _derived_multimedia_roles = {"music", "video", "game", "animation", "production", "a11y"};
    private HashMap<string, uint32> _role_volumes = new HashMap<string, uint32> ();
    private GLib.Settings? _app_settings = null;
""")

rep("""        this.reconnect_to_pulse ();
    }

    ~VolumeControlPulse ()""", """        var schema = SettingsSchemaSource.get_default ().lookup ("org.ayatana.indicator.sound", true);
        if (schema != null && schema.has_key ("app-volumes")) {
            _app_settings = new GLib.Settings ("org.ayatana.indicator.sound");
            _app_settings.changed["app-volumes"].connect (() => {
                if (_pulse_use_stream_restore) {
                    sync_app_entries.begin ();
                    follow_all ();
                }
            });
        }

        this.reconnect_to_pulse ();
    }

    ~VolumeControlPulse ()""")

rep("""        if (message.get_message_type () == DBusMessageType.SIGNAL) {
            string active_role_objp = _objp_role_alert;""", """        if (message.get_message_type () == DBusMessageType.SIGNAL && message.get_member () == "VolumeUpdated") {
            string? role = role_of_entry (message.get_path ());
            if (role != null) {
                uint32 rtype = 0, rvolume = 0;
                VariantIter riter = message.get_body ().get_child_value (0).iterator ();
                if (riter.next ("(uu)", &rtype, &rvolume)) {
                    uint32 v = rvolume;
                    /* Filters run in GDBus' worker thread. */
                    Idle.add (() => {
                        role_volume_changed (role, v);
                        return Source.REMOVE;
                    });
                }
            }
        }

        if (message.get_message_type () == DBusMessageType.SIGNAL) {
            string active_role_objp = _objp_role_alert;""")

rep("""                var builder = new VariantBuilder (VariantType.OBJECT_PATH_ARRAY);
                builder.add ("o", sink_input_objp);
""", """                var builder = new VariantBuilder (VariantType.OBJECT_PATH_ARRAY);
                /* The active role's entry, and the other roles' for the
                 * streams that follow them. */
                foreach (unowned string objp in new string[] { _objp_role_multimedia, _objp_role_alert, _objp_role_alarm, _objp_role_phone })
                    builder.add ("o", objp);
""")

rep("""    private void handle_new_sink_input_cb (Context c, SinkInputInfo? i, int eol)
    {
        if (i == null)
            return;

        add_sink_input_into_list (i);
    }""", """    private void handle_new_sink_input_cb (Context c, SinkInputInfo? i, int eol)
    {
        if (i == null)
            return;

        add_sink_input_into_list (i);
        if (_pulse_use_stream_restore)
            apply_follow_volume (c, i);
    }

    private string? role_of_entry (string? path)
    {
        if (path == null)
            return null;
        if (path == _objp_role_multimedia)
            return "multimedia";
        if (path == _objp_role_alert)
            return "alert";
        if (path == _objp_role_alarm)
            return "alarm";
        if (path == _objp_role_phone)
            return "phone";
        return null;
    }

    /* The role whose volume a stream follows. */
    private string base_role_of (string? role)
    {
        if (role != null) {
            if (role in _valid_roles)
                return role;
            if (role in _derived_alert_roles)
                return "alert";
        }
        return "multimedia";
    }

    /* What module-stream-restore keeps a stream without a role by. */
    private static string? app_key_of (Proplist p)
    {
        unowned string? id = p.gets (Proplist.PROP_APPLICATION_ID);
        if (id != null && id != "")
            return id;
        unowned string? name = p.gets (Proplist.PROP_APPLICATION_NAME);
        if (name != null && name != "")
            return name;
        return null;
    }

    private double app_factor (string? key)
    {
        if (key == null || _app_settings == null)
            return 1.0;
        double factor = 1.0;
        if (_app_settings.get_value ("app-volumes").lookup (key, "d", out factor))
            return factor.clamp (0.0, 1.0);
        return 1.0;
    }

    /* A stream's volume: its base role's, scaled by its app's own volume.
     * A stream of a role whose entry module-stream-restore keeps (the four
     * roles and the derived ones) has it from there already, unless its app
     * has its own volume; a call's stream is left alone. */
    private void apply_follow_volume (Context c, SinkInputInfo i)
    {
        unowned string? role = i.proplist.gets (Proplist.PROP_MEDIA_ROLE);
        if (role == "phone" || i.has_volume == 0 || i.volume_writable == 0)
            return;
        bool kept = role != null && (role in _valid_roles || role in _derived_alert_roles || role in _derived_multimedia_roles);
        double factor = app_factor (app_key_of (i.proplist));
        if (kept && factor >= 1.0)
            return;
        string base_role = base_role_of (role);
        if (!_role_volumes.has_key (base_role))
            return;
        PulseAudio.Volume target = (PulseAudio.Volume) Math.round (_role_volumes[base_role] * factor);
        if (i.volume.max () == target)
            return;
        unowned CVolume cvol = i.volume;
        cvol.scale (target);
        c.set_sink_input_volume (i.index, cvol, null);
    }

    private void follow_all_cb (Context c, SinkInputInfo? i, int eol)
    {
        if (i != null)
            apply_follow_volume (c, i);
    }

    private void follow_all ()
    {
        if (context != null && context.get_state () == Context.State.READY)
            context.get_sink_input_info_list (follow_all_cb);
    }

    private void role_volume_changed (string role, uint32 volume)
    {
        if (_role_volumes.has_key (role) && _role_volumes[role] == volume)
            return;
        _role_volumes[role] = volume;
        if (role == "alert") {
            sync_derived_entries.begin (_derived_alert_roles, volume);
        } else if (role == "multimedia") {
            sync_derived_entries.begin (_derived_multimedia_roles, volume);
            sync_app_entries.begin ();
        }
        follow_all ();
    }

    /* The derived roles' entries take their base role's volume, applied to
     * their streams playing now too. */
    private async void sync_derived_entries (string[] roles, uint32 volume)
    {
        foreach (unowned string r in roles) {
            var builder = new VariantBuilder (new VariantType ("a(uu)"));
            builder.add ("(uu)", 0, volume);
            string name = "sink-input-by-media-role:" + r;
            try {
                yield _pconn.call ("org.PulseAudio.Ext.StreamRestore1", "/org/pulseaudio/stream_restore1",
                        "org.PulseAudio.Ext.StreamRestore1", "AddEntry",
                        new Variant ("(ssa(uu)bb)", name, "", builder, false, true),
                        null, DBusCallFlags.NONE, -1);
            } catch (GLib.Error e) {
                warning ("unable to set the stream restore entry %s (%s)", name, e.message);
            }
        }
    }

    /* The entries of the apps' streams without a role take the multimedia
     * volume, scaled by the app's own volume. */
    private async void sync_app_entries ()
    {
        if (!_role_volumes.has_key ("multimedia"))
            return;
        uint32 base_volume = _role_volumes["multimedia"];
        string id_prefix = "sink-input-by-application-id:";
        string name_prefix = "sink-input-by-application-name:";
        try {
            var reply = yield _pconn.call ("org.PulseAudio.Ext.StreamRestore1", "/org/pulseaudio/stream_restore1",
                    "org.freedesktop.DBus.Properties", "Get",
                    new Variant ("(ss)", "org.PulseAudio.Ext.StreamRestore1", "Entries"),
                    null, DBusCallFlags.NONE, -1);
            Variant entries;
            reply.get ("(v)", out entries);
            VariantIter iter = entries.iterator ();
            Variant? entry = null;
            while ((entry = iter.next_value ()) != null) {
                string path = entry.get_string ();
                var name_reply = yield _pconn.call ("org.PulseAudio.Ext.StreamRestore1.RestoreEntry", path,
                        "org.freedesktop.DBus.Properties", "Get",
                        new Variant ("(ss)", "org.PulseAudio.Ext.StreamRestore1.RestoreEntry", "Name"),
                        null, DBusCallFlags.NONE, -1);
                Variant name_variant;
                name_reply.get ("(v)", out name_variant);
                string name = name_variant.get_string ();
                string? key = null;
                if (name.has_prefix (id_prefix))
                    key = name.substring (id_prefix.length);
                else if (name.has_prefix (name_prefix))
                    key = name.substring (name_prefix.length);
                if (key == null)
                    continue;
                var builder = new VariantBuilder (new VariantType ("a(uu)"));
                builder.add ("(uu)", 0, (uint32) Math.round (base_volume * app_factor (key)));
                yield _pconn.call ("org.PulseAudio.Ext.StreamRestore1.RestoreEntry", path,
                        "org.freedesktop.DBus.Properties", "Set",
                        new Variant ("(ssv)", "org.PulseAudio.Ext.StreamRestore1.RestoreEntry", "Volume", builder.end ()),
                        null, DBusCallFlags.NONE, -1);
            }
        } catch (GLib.Error e) {
            warning ("unable to update the stream restore entries of apps (%s)", e.message);
        }
    }

    /* The four roles' volumes, read once stream restore is in use. */
    private async void read_role_volumes ()
    {
        foreach (unowned string role in _valid_roles) {
            string? objp = role == "multimedia" ? _objp_role_multimedia : role == "alert" ? _objp_role_alert
                         : role == "alarm" ? _objp_role_alarm : _objp_role_phone;
            if (objp == null)
                continue;
            try {
                var reply = yield _pconn.call ("org.PulseAudio.Ext.StreamRestore1.RestoreEntry", objp,
                        "org.freedesktop.DBus.Properties", "Get",
                        new Variant ("(ss)", "org.PulseAudio.Ext.StreamRestore1.RestoreEntry", "Volume"),
                        null, DBusCallFlags.NONE, -1);
                Variant volume;
                reply.get ("(v)", out volume);
                uint32 type = 0, value = 0;
                VariantIter iter = volume.iterator ();
                if (iter.next ("(uu)", &type, &value))
                    role_volume_changed (role, value);
            } catch (GLib.Error e) {
                warning ("unable to read the volume of role %s (%s)", role, e.message);
            }
        }
    }""")

rep("""            /* Restore volume and update default entry */
            update_active_sink_input.begin (-1);
            _pulse_use_stream_restore = true;""", """            /* Restore volume and update default entry */
            update_active_sink_input.begin (-1);
            _pulse_use_stream_restore = true;
            _role_volumes.clear ();
            read_role_volumes.begin ();""")
open(p, "w").write(s)

p = root + "/data/org.ayatana.indicator.sound.gschema.xml"
s = open(p).read()
anchor = """    <key name="global-mute" type="b">"""
rep(anchor, """    <key name="app-volumes" type="a{sd}">
      <default>{}</default>
      <summary>Volume of each app</summary>
      <description>The fraction (0 to 1) of the volume an app's streams follow (media for streams without a role or with a desktop role, notifications for event sounds), by the app's PulseAudio application.id, or its application.name when it has none (the names module-stream-restore keeps volumes by). Set in Settings > Sound; an app not listed plays at the volume it follows.</description>
    </key>
""" + anchor)
open(p, "w").write(s)
print("ok")
