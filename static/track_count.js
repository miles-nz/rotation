// "1 track" or "12 tracks", for the buttons that say how many they'll change.
function trackCount(count) {
    return `${count.toLocaleString()} track${count === 1 ? "" : "s"}`;
}
