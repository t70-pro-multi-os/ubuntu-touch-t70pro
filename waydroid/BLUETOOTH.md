# Bluetooth for Android apps in Waydroid on the T70 Pro

## What reaches Android without this

- **Audio to Bluetooth headphones.** Waydroid's audio HAL
  (hardware/waydroid audio_hw.c) plays and records through ALSA's `pulse`
  plugin on the host's PulseAudio socket (waydroid tools/helpers/lxc.py binds
  it into the container). A headset connected on the host (A2DP; HFP for its
  microphone) therefore carries Android's sound too.
- **Bluetooth keyboards and mice.** They are host input devices: Lomiri/Mir
  sends their events to the Waydroid window over Wayland, and Waydroid's
  hwcomposer injects them into Android through uinput.
- **Not game controllers.** Wayland carries no gamepad events and Waydroid
  passes no evdev devices.
- **Not apps that talk to Bluetooth devices**: BLE scanning and GATT
  (watches, bands, sensors, IoT), classic RFCOMM/SPP, Bluetooth MIDI,
  pairing from Android. Waydroid shipped a simulated controller
  (`android.hardware.bluetooth@1.1-service.sim`) and removed the Bluetooth
  apps.

## Options looked at

1. **ChromeOS ARC++ style bridge** (Android's Bluetooth calls answered by
   the host's BlueZ, both sides at once, pairing on the host). Chrome's side
   is public (components/arc/bluetooth), ARC's Android side never was.
   Rebuilding it means a BlueZ D-Bus backend below Android's Bluetooth
   service (adapter, GATT client and server, scanner, sockets), inside the
   com.android.bt APEX in Android 16: months of work, moved by every Android
   update.
2. **An emulated controller translating HCI to BlueZ D-Bus.** ATT has to be
   forwarded byte for byte while BlueZ runs its own GATT client on the same
   link; fragile.
3. **A second controller** (a USB dongle) for Android. The T70 has one radio;
   with a dongle this design hands Android that one instead (hci1).
4. **The host's controller handed to Android over the Linux HCI user
   channel** (chosen, opt-in). AOSP's default AIDL Bluetooth HAL
   (hardware/interfaces bluetooth/aidl/default, NetBluetoothMgmt) already
   drives a Linux controller this way; Android then runs its own full stack
   on the real radio.

## Why a broker on the host

Waydroid's container has its own network namespace (veth on waydroid0), and
the kernel has no Bluetooth sockets outside the initial one
(net/bluetooth/af_bluetooth.c, `bt_sock_create`: `net != &init_net` →
EAFNOSUPPORT). The HAL in the container therefore cannot open hci0, nor the
management channel, itself. A socket opened on the host keeps working when
another namespace uses it, so a host service opens it and passes it in.

## How it works

- **Android's Bluetooth switch is the opt-in.** Turning Bluetooth on in
  Android hands it the controller; turning it off gives it back. No step on
  the host. `waydroid-bluetooth off` (root; pkexec asks) refuses Android the
  controller altogether and turns Bluetooth off in Android if it has it;
  `waydroid-bluetooth on` undoes that; `waydroid-bluetooth status`. The
  refusal is the file /var/lib/waydroid/bluetooth-handover.disabled.
- **Starting Waydroid never takes the controller.** Android restores
  Bluetooth from its last session at boot. The image turns it off at every
  boot (init.waydroid.bluetooth.rc, after sys.boot_completed) and then sets
  waydroid.bluetooth.ready; it declares ro.waydroid.bluetooth.gate=1, and the
  broker refuses requests until Android has booted and, with the gate, until
  waydroid.bluetooth.ready is 1. So Bluetooth in Android is off after every
  start of Waydroid until the user turns it on.
- **waydroid-bt-broker** (waydroid-packaging, socket-activated:
  waydroid-bt-broker.socket on /run/waydroid-bt/broker.sock, group 1002,
  Android's AID_BLUETOOTH, the HAL's group) is bound into the container at
  /dev/socket/waydroid-bt (patch 0021). When Android turns Bluetooth on, the
  HAL connects and sends `open 0`. Refused (`waydroid-bluetooth off`, or
  Android still starting): `error …`, Android's Bluetooth fails to turn on
  and the host keeps the controller. Otherwise the broker records whether
  BlueZ had the adapter on, powers the controller off for BlueZ
  (MGMT_OP_SET_POWERED 0; the kernel refuses the user channel of a powered
  controller), opens the user channel (retrying 2 s while BlueZ lets go),
  passes it with SCM_RIGHTS, answers `ok`, and shows a notification
  ("Android에서 블루투스를 쓰는 동안 우분투 블루투스가 잠시 멈춥니다"). One owner at a time: a second request gets
  `error busy`.
- **The HAL** (hardware-interfaces-bluetooth-waydroid-broker.patch) asks the
  broker whenever its socket exists, and keeps the connection open while it
  has the controller. On close (Android's Bluetooth off, or Waydroid
  stopping or crashing and the HAL dying) both sockets close, the kernel
  gives hci0 back, BlueZ adds the adapter again, the broker powers it on if
  it was on before, BlueZ reconnects the trusted devices, and a notification
  says Bluetooth is back on Ubuntu. Without the broker socket the HAL
  behaves as upstream.
- **The image** (device-waydroid-bluetooth-host-controller.patch) uses
  `android.hardware.bluetooth-service.default` instead of the simulated HAL,
  keeps the Bluetooth apps, has Bluetooth off at first boot
  (`def_bluetooth_on` false) and turns it off at every boot (above).

## Limits

- No simultaneous use: Android's Bluetooth on means Ubuntu's Bluetooth off
  (headphones, keyboard, mouse disconnect from Ubuntu until it is given
  back).
- Bonds are per side (separate keys). A device paired in one stack has to
  be paired again in the other, and pairing it in one may make the other
  side's bond fail, since both use the same controller address.

## Device checks

Read-only, as phablet:
```
waydroid-bluetooth status
systemctl status waydroid-bt-broker.socket --no-pager
busctl --system get-property org.bluez /org/bluez/hci0 org.bluez.Adapter1 Powered
journalctl -b -u waydroid-bt-broker --no-pager | tail -20
```
In Waydroid, as root (the user):
```
sudo waydroid shell -- sh -c 'ls -l /dev/socket/waydroid-bt; dumpsys bluetooth_manager | head -30; logcat -d -s android.hardware.bluetooth.service.default | tail -20'
```
Expected: after Waydroid starts, Android's Bluetooth is off and the host
adapter stays powered (`getprop waydroid.bluetooth.ready` is 1 in Android).
Turning Bluetooth on in Android logs "hci interface 0 ready (from
waydroid-bt-broker)", the host adapter disappears from BlueZ and the
notification shows; turning it off brings the adapter back powered and the
host's trusted devices reconnect. With `waydroid-bluetooth off`, turning it
on in Android fails with "waydroid-bt-broker: error refused on the host".
