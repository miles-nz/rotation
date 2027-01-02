// Prepares a .results-table for a phone, where style.css shows each row
// stacked: the title and artist, then the other details in a line under them.
// Each cell is given its column's name (from the header's data-col or
// data-sort) to be placed by, and its label. There are no headers to tap there,
// so sortable tables also get a "Sort by" menu, which works through them.
function stackOnPhones(table) {
    const heads = [...table.querySelectorAll("thead th")];
    const columns = heads.map((th) => ({
        key: th.dataset.col || th.dataset.sort,
        label: th.firstChild ? th.firstChild.textContent.trim() : "",
    }));

    function labelCells() {
        table.querySelectorAll("tbody tr:not(.preview-row)").forEach((row) => {
            [...row.children].forEach((td, i) => {
                const { key, label } = columns[i];
                if (key) td.classList.add(`cell-${key}`);
                if (label) td.dataset.label = label;
                td.classList.toggle("blank", !td.textContent.trim() && !td.querySelector("input, img, button"));
            });
        });
    }
    labelCells();
    // Sorting and previewing rebuild the rows.
    new MutationObserver(labelCells).observe(table.tBodies[0], { childList: true });

    const selectAll = table.querySelector("#select-all");
    if (selectAll) {
        const label = document.createElement("label");
        selectAll.before(label);
        label.append(selectAll, Object.assign(document.createElement("span"), { textContent: "Select all" }));
    }

    const sortable = heads.filter((th) => th.classList.contains("sortable"));
    if (sortable.length) {
        const bar = document.createElement("div");
        bar.className = "phone-sort";
        const menu = document.createElement("select");
        menu.setAttribute("aria-label", "Sort by");
        sortable.forEach((th) => menu.add(new Option(columns[heads.indexOf(th)].label, th.dataset.sort)));
        const reverse = document.createElement("button");
        reverse.type = "button";
        reverse.className = "button secondary";
        reverse.setAttribute("aria-label", "Reverse the order");
        bar.append(menu, reverse);
        table.before(bar);

        const head = () => sortable.find((th) => th.dataset.sort === menu.value);
        function showCurrent() {
            const current = sortable.find((th) => th.querySelector(".sort-arrow").textContent);
            if (!current) return;
            menu.value = current.dataset.sort;
            reverse.textContent = current.querySelector(".sort-arrow").textContent;
        }
        menu.addEventListener("change", () => head().click());
        reverse.addEventListener("click", () => head().click());
        sortable.forEach((th) => th.addEventListener("click", showCurrent));
        showCurrent();
    }
    table.classList.add("stacks");
}
