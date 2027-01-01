const workspace = document.querySelector("#register-workspace");
const fullscreenButton = document.querySelector("#table-fullscreen");

const columnPositions = Array.from(document.querySelectorAll("[data-column-select]"));
for (const position of columnPositions) {
    position.addEventListener("change", () => {
        const other = columnPositions.find(field => field !== position && field.value === position.value);
        const previous = position.dataset.previous;
        if (other) {
            other.value = previous;
            other.dataset.previous = previous;
        }
        position.dataset.previous = position.value;
    });
    position.dataset.previous = position.value;
}

function updateFullscreen() {
    const expanded = document.fullscreenElement === workspace ||
        workspace.classList.contains("register-expanded");
    fullscreenButton.textContent = expanded ? "Exit full screen" : "Full screen table";
    fullscreenButton.setAttribute("aria-expanded", String(expanded));
}

function closeExpandedTable() {
    workspace.classList.remove("register-expanded");
    document.body.classList.remove("register-expansion-active");
    updateFullscreen();
    fullscreenButton.focus();
}

fullscreenButton.addEventListener("click", async () => {
    if (workspace.classList.contains("register-expanded")) {
        closeExpandedTable();
        return;
    }
    if (document.fullscreenElement === workspace) {
        await document.exitFullscreen();
        return;
    }
    if (workspace.requestFullscreen) {
        try {
            await workspace.requestFullscreen();
            return;
        } catch {
            // Embedded browsers can disable native full screen.
        }
    }
    workspace.classList.add("register-expanded");
    document.body.classList.add("register-expansion-active");
    updateFullscreen();
});

document.addEventListener("fullscreenchange", updateFullscreen);
document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && workspace.classList.contains("register-expanded")) {
        closeExpandedTable();
    }
});
fullscreenButton.hidden = false;
updateFullscreen();
