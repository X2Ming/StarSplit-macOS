on run argv
    set photoshopPath to item 1 of argv
    set scriptSource to item 2 of argv
    using terms from application id "com.adobe.Photoshop"
        with timeout of 3600 seconds
            tell application photoshopPath
                return do javascript scriptSource
            end tell
        end timeout
    end using terms from
end run
