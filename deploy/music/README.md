# Q Music for macOS

The signed-in Mac starts a single outbound SSH connection to Q. No incoming Mac port is opened. The Q gateway accepts direct private owner texts only. No LLM or web tool receives a music control. The local helper supports a fixed set of Apple events. Song names are passed as parameters and never executed. Only songs already in your Music library are searched. The Mac needs to be awake and online.

Run `bash deploy/music/install.sh` on a Mac with Xcode Command Line Tools and an existing Connect Q SSH configuration. The installer also accepts a private `~/Library/Application Support/Q Music/connection.json` with fields `server` and `identity` (trusted SSH host and absolute key path). It installs the locally signed app in ~/Applications and a per-user login agent. Allow Q Music under Privacy & Security → Automation → Music when prompted.

Try the following in your private Q Telegram chat.

- What's playing on my Mac?
- Check my Apple Music connection
- List my Apple Music playlists
- Play my playlist Morning
- Find Sunrise in my music library
- Play Sunrise on Apple Music
- Pause music / Resume music / Next track / Previous track
- Rewind 20 seconds on Apple Music
- Set music volume to 35%
- Music shuffle on / Music repeat one
- Pause music in 20 minutes / Cancel music sleep timer
- Create an Apple Music playlist called Weekend
- Add this song to my playlist Weekend
- List AirPlay devices / Switch AirPlay to Office

The sleep timer runs on the Mac until it fires, the helper exits, or the user cancels it. A disconnected Mac does not queue changes. Only explicit playlist additions and creation are supported. There is no deletion or purchase operation. Never give the model direct access to the SSH key.

Stop the helper with `launchctl bootout "gui/$(id -u)/in.formulaworks.q.music"` and remove its LaunchAgent to prevent it starting again on login. Revoke Automation in System Settings to withdraw Music access.
