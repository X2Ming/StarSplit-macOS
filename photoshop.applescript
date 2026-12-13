on run argv
    set photoshopPath to item 1 of argv
    set scriptFile to (POSIX file (item 2 of argv)) as alias
    using terms from application id "com.adobe.Photoshop"
        with timeout of 3600 seconds
            tell application photoshopPath
                do javascript scriptFile
            end tell
        end timeout
    end using terms from
end run
