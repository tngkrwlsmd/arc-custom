# ARC KO

Android Remote Control MCP의 한국어 및 MuMu 호환 수정판입니다. GPLv3 이상 라이선스의 [공식 소스](https://github.com/danielealbano/android-remote-control-mcp)와 이 저장소의 패치를 사용합니다.

## 설치 및 업데이트

[Releases](https://github.com/tngkrwlsmd/arc-custom/releases/latest)에서 APK를 내려받아 설치합니다. 비공개 저장소이므로 브라우저에서 GitHub에 로그인해야 합니다. 기존 KO판과 동일한 앱 ID 및 서명을 사용하며 공식판은 별도 앱으로 유지됩니다.

자동 업데이트 확인: 앱 정보 → 업데이트 접근 권한에서 이 저장소에만 접근하는 GitHub 세부 권한 토큰(Contents: 읽기 전용)을 기기에서 직접 입력합니다. 토큰은 AndroidKeyStore를 이용해 암호화하며 APK에 포함하지 않습니다. 실제 설치는 Android의 확인 절차를 거칩니다.

## 빌드

매일 03:17 KST에 공식 안정 릴리스를 확인하고 새 버전만 GitHub-hosted Runner에서 빌드합니다. 번역 누락 또는 패치 충돌, 컴파일 및 검증 실패 시 배포하지 않습니다. 완성된 APK, SHA-256, 원본 커밋 및 빌드 정보는 비공개 Releases에 저장됩니다. MuMu와 실제 스마트폰의 동작 테스트는 별개입니다.

공식 릴리스 APK의 검증된 터널 네이티브 라이브러리와 위치 데이터 자산을 재사용하며, Java/Kotlin 앱 코드와 ngrok Java 래퍼는 해당 버전 소스에서 빌드합니다. 원본 버전과 커밋은 릴리스의 release.json에서 확인할 수 있습니다.
