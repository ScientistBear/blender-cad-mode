# Install CAD Mode on Windows with an AI assistant

Paste everything in the box below into an AI assistant that can run PowerShell on your PC
(for example Claude Code, or the Claude desktop app with a terminal).

````text
Install the Blender extension "CAD Mode" on this Windows PC from its GitHub releases:
https://github.com/ScientistBear/blender-cad-mode

Use PowerShell. Work through these steps in order and tell me what you find at each one.

1. Find Blender.
   - Look for blender.exe in "C:\Program Files\Blender Foundation\Blender *\" and in every Steam
     library's "steamapps\common\Blender\" folder. Steam libraries are listed in
     "C:\Program Files (x86)\Steam\steamapps\libraryfolders.vdf".
     Also check `Get-Command blender -ErrorAction SilentlyContinue`.
   - Run `& <path> --version` on each one you find. CAD Mode needs Blender 4.2 or newer.
   - If there is more than one, ask me which one to use. If there are none, stop and tell me.
   - If the only one is the Microsoft Store version, skip to the "If the command line fails" section.

2. Make sure Blender is closed: `Get-Process blender -ErrorAction SilentlyContinue`.
   If it is running, ask me to save my work and close it. Never kill Blender yourself.

3. Download the extension zip from the latest release (don't unzip it):
   $rel = Invoke-RestMethod https://api.github.com/repos/ScientistBear/blender-cad-mode/releases/latest
   $asset = $rel.assets | Where-Object name -like "cad_mode-*.zip" | Select-Object -First 1
   $zip = Join-Path $env:USERPROFILE "Downloads\$($asset.name)"
   Invoke-WebRequest $asset.browser_download_url -OutFile $zip
   (If Windows PowerShell 5.1 fails with an SSL/TLS error, run
   [Net.ServicePointManager]::SecurityProtocol = 'Tls12' and try again.)
   If $asset.digest is set (it looks like "sha256:..."), check the download and stop if it says False:
   ($asset.digest -replace '^sha256:', '') -eq (Get-FileHash $zip -Algorithm SHA256).Hash

4. Back up my Blender preferences. They are in
   "$env:APPDATA\Blender Foundation\Blender\<major.minor>\config\userpref.blend", for example 5.3 for Blender 5.3.1.
   Copy that file to "userpref.blend.before-cad-mode" in the same folder. If it doesn't exist, that's fine; say so.

5. Install with Blender's own extension command:
   & <blender.exe> --command extension install-file -r user_default -e $zip
   It should print STATUS Installed "cad_mode" (or Reinstalled "cad_mode").
   IMPORTANT: never add --factory-startup to this command. With -e it saves factory-default
   preferences over mine and turns off all my other add-ons.

6. Check that it worked. Write this to "$env:TEMP\cadm_check.py":
   import bpy, sys, addon_utils
   mods = sorted(a.module for a in bpy.context.preferences.addons)
   m = sys.modules.get("bl_ext.user_default.cad_mode")
   print("CADM_ADDONS", len(mods), mods)
   print("CADM_VERSION", addon_utils.module_bl_info(m).get("version") if m else None)
   Then run: & <blender.exe> -b --python "$env:TEMP\cadm_check.py"
   CADM_VERSION should be a version like (1, 2, 0), and my other add-ons should still be in the list.
   If CADM_VERSION is None, the files are installed but the add-on isn't switched on. That happens when Blender
   has never saved preferences. Write this to "$env:TEMP\cadm_enable.py":
   import bpy
   print("CADM_ENABLE", bpy.ops.preferences.addon_enable(module="bl_ext.user_default.cad_mode"))
   print("CADM_SAVE", bpy.ops.wm.save_userpref())
   Run & <blender.exe> -b --python "$env:TEMP\cadm_enable.py", then run the check again.
   Delete both scripts afterwards.

7. Tell me how to start it: open Blender, and in the 3D View header open the mode menu
   (where it says Object Mode) and pick "CAD Mode", right under Edit Mode. Ctrl+Alt+C also toggles it.

If the command line fails (Blender not found, Microsoft Store Blender, or an error in step 5):
tell me the error, then walk me through installing it by hand. Open Blender and drag the zip from
Downloads into the Blender window. Or use Edit > Preferences > Get Extensions > the small down-arrow at the
top right > Install from Disk..., and pick the zip.

Don't change any other Blender settings, and don't delete anything apart from the scripts you wrote.
````

To update CAD Mode later, give the assistant the same prompt again: it installs the newest release over the old one.
