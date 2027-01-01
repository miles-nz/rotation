// Makes a logo's shine go round when it's hovered over or tapped, and follow the
// phone as it's tilted (see tilt.js). `around` is what counts as the logo for
// hovers and taps. Only pass `mayAsk` where a tap doesn't leave the page, as it
// can make an iPhone ask for permission.
function setUpLogo(around, { mayAsk = false } = {}) {
    const logo = around.querySelector(".logo");
    // Not just :hover in the CSS, so that the shine always finishes its turn, even if the mouse leaves first.
    const turn = () => logo.classList.add("turning");
    // A finger also "enters" when it starts a scroll here, so on a phone only a tap counts.
    around.addEventListener("pointerenter", (event) => { if (event.pointerType !== "touch") turn(); });
    around.addEventListener("click", turn);
    logo.addEventListener("animationend", () => logo.classList.remove("turning"));
    // The homepage's also goes round once as the page opens, along with the name (see home.html).
    if (around.matches(".wordmark")) turn();
    tilt.follow(logo, mayAsk ? around : null);
}
