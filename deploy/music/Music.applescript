-- Data arrives as Apple event parameters, never as script source.
on musicCommand(verb, targetName)
  using terms from application "Music"
    tell application id "com.apple.Music"
      if verb is "status" and not running then return "Music is closed on your Mac."
      if verb is "volume" then
        if targetName is not "" then
          set v to targetName as integer
          if v < 0 or v > 100 then error "Invalid volume"
          set sound volume to v
        end if
        return "Apple Music volume is " & (sound volume as text) & "%."
      else if verb is "outputs" then
        set devices to name of every AirPlay device whose available is true
        return my showList("Available outputs", devices)
      else if verb is "output" then
        set devices to every AirPlay device whose name is targetName and available is true
        if (count of devices) is not 1 then return "I need one available output with that exact name."
        set current AirPlay devices to devices
        return my showList("Selected output", name of every AirPlay device whose selected is true)
      else if verb is "playlists" then
        set namesFound to name of every user playlist
        return my showList("Apple Music playlists", namesFound)
      else if verb is "library" then
        return "Apple Music is connected on your Mac. " & (count of user playlists) & " playlists."
      else if verb is "shuffle" then
        set shuffle enabled to (targetName is "on")
        if shuffle enabled then return "Shuffle is on."
        return "Shuffle is off."
      else if verb is "repeat" then
        if targetName is "all" then
          set song repeat to all
        else if targetName is "one" then
          set song repeat to one
        else
          set song repeat to off
        end if
        return "Repeat is " & (song repeat as text) & "."
      else if verb is "play" then
        play
      else if verb is "pause" then
        if running then pause
      else if verb is "stop" then
        if running then stop
      else if verb is "rewind" then
        set pos to (player position) - (targetName as integer)
        if pos < 0 then set pos to 0
        set player position to pos
      else if verb is "next" then
        next track
      else if verb is "previous" then
        previous track
      else if verb is "playlist" or verb is "create" or verb is "add" then
        set found to every user playlist whose name is targetName
        if verb is "create" then
          if (count of found) > 0 then return "That playlist already exists."
          set made to make new user playlist with properties {name:targetName}
          return "Created “" & (name of made) & "” in Apple Music."
        end if
        if (count of found) is not 1 then return "I need one playlist with that exact name."
        set pl to item 1 of found
        if verb is "add" then
          if player state is stopped then return "Nothing is playing."
          set tid to persistent ID of current track
          if (count of (every track of pl whose persistent ID is tid)) > 0 then return "That song is already in the playlist."
          duplicate current track to pl
          return "Added the current track to “" & (name of pl) & "”."
        end if
        if (count of tracks of pl) = 0 then return "That playlist is empty."
        play pl
      else if verb is "track" or verb is "search" then
        set found to search library playlist 1 for targetName
        if (count of found) = 0 then return "I couldn’t find that in your Mac music library."
        if verb is "search" then
          set results to {}
          repeat with idx from 1 to (my smaller(count of found, 8))
            set t to item idx of found
            set end of results to (name of t as text) & " — " & (artist of t as text)
          end repeat
          return my showList("From your library", results)
        end if
        if (count of found) > 1 then
          set exactTracks to every track of library playlist 1 whose name is targetName
          if (count of exactTracks) is not 1 then return "There are several matches. Include the artist with the song title."
          set found to exactTracks
        end if
        play item 1 of found
      else if verb is not "status" then
        return "Unsupported music control."
      end if
      if verb is not "status" then delay 0.3
      if player state is stopped then return "Nothing is playing in Apple Music."
      set t to current track
      if player state is playing then
        set labelText to "Playing "
      else
        set labelText to "Paused on "
      end if
      return labelText & (name of t as text) & " — " & (artist of t as text)
    end tell
  end using terms from
end musicCommand

on smaller(a, b)
  if a < b then return a
  return b
end smaller

on showList(heading, valuesFound)
  if (count of valuesFound) = 0 then return heading & " · none"
  set summary to heading & " · " & (count of valuesFound)
  repeat with i from 1 to (my smaller(count of valuesFound, 25))
    set summary to summary & linefeed & "• " & item i of valuesFound
  end repeat
  return summary
end showList
