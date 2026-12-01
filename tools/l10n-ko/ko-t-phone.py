T = {
    "Call forwarding can’t be changed right now.": "지금은 착신전환을 변경할 수 없습니다.",
    "Forward every incoming call": "항상 착신전환",
    "Redirects all phone calls to another number.": "걸려 오는 모든 전화를 다른 번호로 돌립니다.",
    "Forward incoming calls when:": "다음 경우에 착신전환:",
    "I’m on another call": "통화 중일 때",
    "I don’t answer": "응답이 없을 때",
    "My phone is unreachable": "연결할 수 없을 때",
    "Contacts…": "연락처…",
    "Could not forward to this contact": "이 연락처로 착신전환할 수 없습니다",
    "Contact not associated with any phone number.": "이 연락처에 전화번호가 없습니다.",
    "All calls": "모든 전화",
    "Some calls": "일부 전화",
    # wrong before
    "Forward to": "전환할 번호",
    "Off": "꺼짐",
    "Phone": "전화",
    "Dialpad tones": "다이얼패드 소리",
    "Call": "전화 걸기",
    "SIM": "SIM",
    "Lets you answer or start a new call while on another call, and switch between them":
        "통화 중에 다른 전화를 받거나 걸고, 두 통화를 오갈 수 있습니다",
}
DROP = ["Call forwarding status can’t be checked "]
NEW = [
    ("Call forwarding status can’t be checked now. Try again later.",
     "지금은 착신전환 상태를 확인할 수 없습니다. 나중에 다시 시도하세요.",
     ["plugins/phone/CallForwarding.qml:160"], []),
    ("Today", "오늘", ["plugins/phone/dateUtils.js:43"], []),
    ("Yesterday", "어제", ["plugins/phone/dateUtils.js:45"], []),
    ("%1 hour", "%1시간", ["plugins/phone/dateUtils.js:63"], [], None, "%1 hours"),
    ("%1 min", "%1분", ["plugins/phone/dateUtils.js:65"], [], None, "%1 mins"),
    ("%1 sec", "%1초", ["plugins/phone/dateUtils.js:67"], [], None, "%1 secs"),
]
KW = "TRANSLATORS: This is a keyword or name for the phone plugin which is used while searching"
for k, v in [("phone", "전화"), ("services", "서비스"), ("forwarding", "착신전환"), ("waiting", "대기"),
             ("call", "통화"), ("dialpad", "다이얼패드"), ("shortcuts", "바로 가기"), ("numbers", "번호")]:
    NEW.append((k, v, ["plugins/phone/phone.settings"], [KW]))
