T = {
    "Using GPS, Wi-Fi and mobile network info (faster, also indoors).<br>Nearby Wi-Fi access points and cell towers are looked up at BeaconDB, only while an app asks for the location.":
        "GPS, Wi-Fi, 모바일 네트워크 정보 사용(더 빠르고 실내에서도 됨).<br>앱이 위치를 요청할 때만 주변 Wi-Fi 접속 지점과 기지국을 BeaconDB에서 찾습니다.",
    "Using GPS and Wi-Fi info (faster, also indoors).<br>Nearby Wi-Fi access points are looked up at BeaconDB, only while an app asks for the location.":
        "GPS와 Wi-Fi 정보 사용(더 빠르고 실내에서도 됨).<br>앱이 위치를 요청할 때만 주변 Wi-Fi 접속 지점을 BeaconDB에서 찾습니다.",
    "The notifications of snaps and Flatpak apps cannot be turned off here yet, only those of Ubuntu Touch apps.":
        "snap과 Flatpak 앱의 알림은 아직 여기서 끌 수 없고, 우분투 터치 앱의 알림만 끌 수 있습니다.",
    "Saved passwords": "저장된 비밀번호",
    "Nearby devices (Bluetooth)": "주변 기기(블루투스)",
    "Always (set at install)": "항상(설치 때 정해짐)",
    "Never (set at install)": "허용 안 함(설치 때 정해짐)",
    "Documents (read only)": "문서(읽기 전용)",
    "Music (read only)": "음악(읽기 전용)",
    "Pictures (read only)": "사진(읽기 전용)",
    "Videos (read only)": "동영상(읽기 전용)",
    "Show windows (Wayland)": "창 표시(Wayland)",
    "Show windows (X11)": "창 표시(X11)",
    "Desktop services (older ones)": "데스크톱 서비스(이전 방식)",
    "Mount file systems (FUSE)": "파일 시스템 연결(FUSE)",
    "All devices (camera, USB, ...)": "모든 장치(카메라, USB 등)",
}
KW = "TRANSLATORS: This is a keyword or name for the app-permissions plugin which is used while searching"
NEW = [("Connected", "연결됨", ["plugins/app-permissions/Labels.js:199"], [])]
for k, v in [("snap", "snap"), ("flatpak", "flatpak"), ("apps", "앱"), ("application", "애플리케이션"),
             ("default", "기본"), ("browser", "브라우저"), ("email", "이메일"), ("links", "링크"),
             ("notifications", "알림"), ("installed", "설치됨")]:
    NEW.append((k, v, ["plugins/app-permissions/app-permissions.settings"], [KW]))
