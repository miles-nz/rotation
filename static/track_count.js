// "1 track" or "12 tracks", for the buttons that say how many they'll change.
function trackCount(count) {
    return `${count.toLocaleString()} track${count === 1 ? "" : "s"}`;
}

// What a form's main button will do: "Add 12 tracks", "Hide 2 songs", or
// "Add 12, hide 2" when it's both, which has to fit on a phone. idle is for when
// nothing's chosen. to comes after what's added, such as ' to "Road Trip"', if
// there's room.
function actionLabel({ verb, count, things = trackCount(count), to = "", hiding, hidden = trackCount(hiding), idle }) {
    if (count && hiding) return `${verb} ${count}, hide ${hiding}`;
    if (count) return `${verb} ${things}${to}`;
    return hiding ? `Hide ${hidden}` : idle;
}
