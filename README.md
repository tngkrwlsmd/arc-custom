# ARC KO

Android Remote Control MCP의 한국어 및 MuMu 호환 수정판입니다. GPLv3 이상 라이선스의 [공식 소스](https://github.com/danielealbano/android-remote-control-mcp)와 이 저장소의 패치를 사용합니다.

## 설치 및 업데이트

최초 설치는 배포된 한국어판 APK를 설치합니다. 기존 한국어판과 동일한 앱 ID 및 서명을 사용하므로 이후 버전은 앱 위에 업데이트할 수 있습니다. 공식판은 별도 앱으로 유지됩니다.

처음 한 번만 비공개 저장소에 접근할 읽기 전용 토큰을 등록합니다.

1. GitHub의 **Settings → Developer settings → Personal access tokens → Fine-grained tokens**에서 새 토큰을 만듭니다.
2. Resource owner는 `tngkrwlsmd`, Repository access는 **Only select repositories → arc-custom**으로 제한합니다.
3. Repository permissions에서 **Contents: Read-only**만 허용합니다. Metadata 읽기 권한은 기본으로 포함됩니다.
4. 앱의 정보 화면에서 **업데이트 접근 권한 → 등록**을 열고 토큰을 입력합니다. 실제 릴리스 접근 검증에 성공한 토큰만 저장합니다. 기존 토큰은 재입력할 필요가 없습니다.

정보 화면에 토큰 등록 여부와 연결 상태가 표시됩니다. **관리**에서 가려진 토큰의 끝 네 자리와 이번 실행의 마지막 연결 확인 시각을 볼 수 있으며, 연결 확인·토큰 변경·제거를 수행할 수 있습니다. 변경 실패 시 기존 토큰을 보존하고, 제거 전에 확인합니다. 토큰은 AndroidKeyStore로 암호화하고 Android 백업 대상에서 제외합니다. APK나 로그, 소스 코드에는 포함하지 않습니다. 토큰을 저장한 뒤에는 앱이 자동으로 새 버전을 확인하고, 앱 안에서 APK를 내려받아 SHA-256·앱 ID·버전 코드·기존 서명 인증서를 검증합니다. 사용자가 릴리스 웹페이지를 열거나 APK를 직접 찾을 필요가 없습니다. 일반 Android 앱에는 무인 설치 권한이 없으므로 마지막 설치 단계에서는 Android 시스템 확인 화면에서 설치를 승인해야 합니다.

## 빌드 및 배포

매일 03:17 KST에 공식 안정 릴리스를 확인하고 새 버전을 GitHub-hosted Runner에서 빌드합니다. 번역 누락, 패치 충돌, 단위 테스트, 컴파일 및 검증 실패 시 배포하지 않습니다. 완성된 APK, SHA-256, 원본 커밋 및 빌드 정보는 비공개 Releases에 저장됩니다. MuMu와 실제 스마트폰의 실기기 동작 테스트는 CI와 별도로 수행해야 합니다.

공식 릴리스 APK의 검증된 터널 네이티브 라이브러리와 위치 데이터 자산을 재사용하며, Java/Kotlin 앱 코드와 ngrok Java 래퍼는 해당 공식 소스에서 빌드합니다. 앱 전용 수정 배포는 네 번째 숫자 버전(예: `1.13.0.1`)을 사용하여 이후 공식 버전(예: `1.13.1`)보다 낮은 순서를 유지합니다. 원본 버전과 커밋은 릴리스의 `release.json`에서 확인할 수 있습니다.

### 커스텀 기능 수정 배포

공식 소스에 기존 한국어·MuMu 및 업데이트 패치를 적용한 다음 `patches/reverse-integration.patch`를 적용합니다. 역방향 연결, 계정 등록·등록 해제, 저장소 접근 및 오류 처리, UI와 관련 테스트가 포함되어 있습니다. 패치 충돌은 빌드 실패로 처리합니다. 로컬 배포판 1.13.0.8(20012680)까지의 설치본을 업데이트할 수 있도록 신규 버전 코드는 20012681 이상이며 공식 버전 및 이전 배포 코드보다 낮아지지 않습니다. 커스텀 수정 배포는 Actions의 ARC KO release에서 patch_release를 선택하고 release_tag와 upstream_tag를 지정합니다. 기존 서명 및 비공개 배포 방식을 유지합니다.
