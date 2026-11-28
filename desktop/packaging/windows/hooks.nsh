; Uninstall hooks (tauri.conf.json > bundle > windows > nsis > installerHooks).
;
; CraftBot's agent starts at login from the Run value "CraftBot"
; (craftbot.py's TASK_NAME). Tauri's uninstaller deletes the Run value named
; after the product, which is also "CraftBot": keep the agent's, and remove
; the app's own Open at Login value, "CraftBot Desktop" (src/login.rs).

!define CRAFTBOT_RUN_KEY "Software\Microsoft\Windows\CurrentVersion\Run"

!macro NSIS_HOOK_PREUNINSTALL
  Var /GLOBAL CraftBotAgentRun
  ClearErrors
  ReadRegStr $CraftBotAgentRun HKCU "${CRAFTBOT_RUN_KEY}" "CraftBot"
!macroend

!macro NSIS_HOOK_POSTUNINSTALL
  ${If} $CraftBotAgentRun != ""
    WriteRegStr HKCU "${CRAFTBOT_RUN_KEY}" "CraftBot" $CraftBotAgentRun
  ${EndIf}
  ${If} $UpdateMode <> 1
    DeleteRegValue HKCU "${CRAFTBOT_RUN_KEY}" "CraftBot Desktop"
    DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run" "CraftBot Desktop"
  ${EndIf}
!macroend
