; Uninstall hooks (tauri.conf.json > bundle > windows > nsis > installerHooks).
;
; Open at Login (src/login.rs) writes the Run value "CraftBot Desktop" and
; its Task Manager state under StartupApproved. On Windows the product is
; named "CraftBot Desktop" (tauri.windows.conf.json), so Tauri's uninstaller
; already deletes that Run value, and never the agent's own "CraftBot"
; (craftbot.py's TASK_NAME). Both of the app's values are removed here too,
; so the cleanup does not depend on the product name.

!macro NSIS_HOOK_POSTUNINSTALL
  ${If} $UpdateMode <> 1
    DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "CraftBot Desktop"
    DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run" "CraftBot Desktop"
  ${EndIf}
!macroend
