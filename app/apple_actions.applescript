-- Data only via argv. Never evaluate transcript text or use it as a destination.
on run argv
    if (count of argv) is not 9 then error "bad arguments"
    set {operation, targetKind, itemTitle, startUnix, endUnix, markerText, expiresUnix, calendarName, reminderName} to argv
    if operation is not in {"check", "commit"} then error "bad operation"
    set epochStart to current date
    set day of epochStart to 1
    set year of epochStart to 1970
    set month of epochStart to January
    set time of epochStart to 8 * hours
    if (time to GMT) is not 28800 then error "expected Shanghai timezone"
    set beginsAt to epochStart + (startUnix as integer)
    set finishesAt to epochStart + (endUnix as integer)
    set expiresAt to epochStart + (expiresUnix as integer)
    if itemTitle is "" or markerText does not start with "OceanVault " then error "bad data"
    if targetKind is "calendar" then
        tell application "Calendar"
            set destinations to every calendar whose name is calendarName and writable is true
            if (count of destinations) is not 1 then error "calendar missing or ambiguous"
            set dest to item 1 of destinations
            set matchesFound to every event of dest whose start date is beginsAt and summary is itemTitle
            if (count of matchesFound) > 1 then error "multiple events"
            if (count of matchesFound) is 1 then
                set currentEvent to item 1 of matchesFound
                if (end date of currentEvent) is not finishesAt then error "time conflict"
                return "existing"
            end if
            if operation is "check" then return "ready"
            if (current date) ≥ expiresAt or (current date) ≥ beginsAt or finishesAt ≤ beginsAt then error "expired"
            set newEvent to make new event at end of events of dest with properties {summary:itemTitle, start date:beginsAt, end date:finishesAt, description:markerText}
            set savedID to uid of newEvent
            set savedEvent to first event of dest whose uid is savedID
            if summary of savedEvent is not itemTitle or start date of savedEvent is not beginsAt or end date of savedEvent is not finishesAt or description of savedEvent is not markerText then error "event verification failed"
            return "verified"
        end tell
    else if targetKind is "reminder" then
        tell application "Reminders"
            set dest to default list
            if (name of dest) is not reminderName then error "default list changed"
            set matchesFound to every reminder of dest whose name is itemTitle
            repeat with savedTask in matchesFound
                if (due date of savedTask) is beginsAt then return "existing"
                if (body of savedTask) is markerText then error "task already moved"
            end repeat
            if operation is "check" then return "ready"
            if (current date) ≥ expiresAt or (current date) ≥ beginsAt then error "expired"
            set newTask to make new reminder at end of reminders of dest with properties {name:itemTitle, due date:beginsAt, remind me date:beginsAt, body:markerText}
            set savedID to id of newTask
            set savedTask to first reminder of dest whose id is savedID
            if name of savedTask is not itemTitle or due date of savedTask is not beginsAt or remind me date of savedTask is not beginsAt or body of savedTask is not markerText then error "task verification failed"
            return "verified"
        end tell
    else
        error "bad destination"
    end if
end run
