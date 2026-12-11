"""Private-release update support. No repository credential is embedded in the APK."""
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
from apply_patch import edit, NS

def main(root):
    edit(root,NS/"services/update/GithubReleaseChecker.kt",[
        ('import javax.inject.Inject','import android.content.Context\nimport dagger.hilt.android.qualifiers.ApplicationContext\nimport javax.inject.Inject',"context import",1),
        ('        // One OkHttp-backed client reused across checks','        @Inject\n        @ApplicationContext\n        lateinit var updateContext: Context\n\n        // One OkHttp-backed client reused across checks',"token context",1),
        ('                            header(HttpHeaders.UserAgent, USER_AGENT)','                            header(HttpHeaders.UserAgent, USER_AGENT)\n                            if (::updateContext.isInitialized) {\n                                PrivateUpdateAccess.read(updateContext)?.let { header(HttpHeaders.Authorization, "Bearer $it") }\n                            }',"repository read authorization",1),
        ('            HttpClient(OkHttp) {','            HttpClient(OkHttp) {\n                followRedirects = false',"disable redirects for credentials",1),
        ('https://api.github.com/repos/danielealbano/android-remote-control-mcp/releases/latest','https://api.github.com/repos/tngkrwlsmd/arc-custom/releases/latest',"custom release endpoint",1),
        ('Logger.w(TAG, "Update check failed: \u0024{e.message}")','Logger.w(TAG, "Update check failed")',"avoid sensitive exception details",1),
    ])
    p=root/NS/"services/update/PrivateUpdateAccess.kt"
    if p.exists():raise RuntimeError("Unexpected token storage source")
    p.write_text((Path(__file__).parent/"PrivateUpdateAccess.kt").read_text(encoding="utf-8"),encoding="utf-8")
    edit(root,NS/"ui/screens/AboutScreen.kt",[
        ('import androidx.compose.material3.CircularProgressIndicator','import androidx.compose.material3.AlertDialog\nimport androidx.compose.material3.OutlinedTextField\nimport androidx.compose.material3.TextButton\nimport androidx.compose.foundation.text.KeyboardOptions\nimport androidx.compose.ui.text.input.KeyboardType\nimport androidx.compose.ui.text.input.PasswordVisualTransformation\nimport androidx.compose.runtime.mutableStateOf\nimport androidx.compose.runtime.remember\nimport androidx.compose.runtime.setValue\nimport com.danielealbano.androidremotecontrolmcp.services.update.PrivateUpdateAccess\nimport androidx.compose.material3.CircularProgressIndicator',"update settings imports",1),
        ('    UpdateCheckStatusText(state = checkState, onOpenUrl = onOpenUrl)\n','''    UpdateCheckStatusText(state = checkState, onOpenUrl = onOpenUrl)
    PrivateReleaseAccessSection(onOpenUrl)
''',"private release access UI",1)])
    p=root/NS/"ui/screens/AboutScreen.kt"
    with p.open("a",encoding="utf-8") as f:f.write((Path(__file__).parent/"PrivateReleaseAccessSection.kt.txt").read_text(encoding="utf-8"))
    resources={
        "values":{
            "arc_private_release_open":"Open Korean releases",
            "arc_update_access":"Update access",
            "arc_update_access_help":"For automatic checks of this private repository, enter a fine-grained GitHub token limited to arc-custom, Contents: read-only. Download in your signed-in browser. Do not use a full account token.",
            "arc_update_access_label":"Read-only token",
            "arc_update_access_save":"Save",
            "arc_update_access_remove":"Remove token",
            "arc_update_access_cancel":"Cancel",
            "arc_update_access_error":"Could not save the token. Use a fine-grained GitHub token."
        },
        "values-ko":{
            "arc_private_release_open":"한국어판 다운로드",
            "arc_update_access":"업데이트 접근 권한",
            "arc_update_access_help":"비공개 저장소의 자동 업데이트 확인에는 arc-custom 저장소의 Contents 읽기 전용 세부 권한 토큰이 필요합니다. APK는 GitHub에 로그인한 브라우저에서 받으세요. 계정 전체 권한 토큰은 사용하지 마세요.",
            "arc_update_access_label":"읽기 전용 토큰",
            "arc_update_access_save":"저장",
            "arc_update_access_remove":"토큰 제거",
            "arc_update_access_cancel":"취소",
            "arc_update_access_error":"토큰을 저장할 수 없습니다. GitHub 세부 권한 토큰을 사용하세요."
        }
    }
    for locale,strings in resources.items():
        target=root/"app/src/main/res"/locale/"arc_custom_update.xml"
        if target.exists():raise RuntimeError("Unexpected custom resources")
        r=ET.Element("resources")
        for name,value in strings.items():ET.SubElement(r,"string",name=name).text=value
        ET.indent(r,space="    ")
        ET.ElementTree(r).write(target,encoding="utf-8",xml_declaration=True)
    print("Private update endpoint and per-device read-only access UI applied.")
if __name__=="__main__":main(Path(sys.argv[1]).resolve())
