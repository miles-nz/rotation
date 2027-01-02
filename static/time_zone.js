// Tells the app this browser's time zone, and how far ahead of UTC you are at
// New Year, so "this year" changes at your midnight and the daily scan runs at
// your time: it has no browser to ask. Only sent when it isn't what's already
// saved. See core/local_year.py and core/schedule_time.py.
(() => {
    // zone is the one picked in Settings, or empty for this browser's.
    const { url, saved, savedZone, zone } = document.currentScript.dataset;

    function newYearOffset() {
        const utc = Date.UTC(new Date().getFullYear() + 1, 0, 1);
        const parts = new Intl.DateTimeFormat("en-US", {
            timeZone: zone || undefined,
            hourCycle: "h23",
            year: "numeric",
            month: "numeric",
            day: "numeric",
            hour: "numeric",
            minute: "numeric",
        }).formatToParts(utc);
        const get = (type) => Number(parts.find((p) => p.type === type).value);
        return (Date.UTC(get("year"), get("month") - 1, get("day"), get("hour"), get("minute")) - utc) / 60000;
    }

    let offset;
    try {
        offset = newYearOffset();
    } catch {
        return; // a zone this browser doesn't know: leave what's saved
    }
    const browserZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (saved === String(offset) && (!browserZone || savedZone === browserZone)) return;
    fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ offset, zone: browserZone || null }),
    }).catch(() => {}); // the next page tries again
})();
