const feedback = document.getElementById("loading-feedback");
const announcement = document.querySelector(".loading-announcement");
let revealTimer;
let releaseTimer;

function stopLoading() {
    clearTimeout(revealTimer);
    clearTimeout(releaseTimer);
    feedback.hidden = true;
    announcement.textContent = "";
}

function startLoading(message, mode = "skeleton") {
    stopLoading();
    revealTimer = setTimeout(() => {
        feedback.dataset.mode = mode;
        feedback.hidden = false;
        announcement.textContent = message;
    }, 180);
    releaseTimer = setTimeout(stopLoading, 30000);
}

window.addEventListener("pageshow", stopLoading);
window.addEventListener("pagehide", stopLoading);
document.addEventListener("click", (event) => {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest("a[href]");
    if (!link || (link.target && link.target !== "_self") || link.hasAttribute("download")) return;
    const destination = new URL(link.href);
    if (destination.origin !== location.origin || link.getAttribute("href").startsWith("#")) return;
    if (destination.hash && destination.pathname === location.pathname && destination.search === location.search) return;
    startLoading("Loading page…");
});

document.addEventListener("submit", async (event) => {
    if (event.defaultPrevented) return;
    const form = event.target;
    if (form.id !== "excel-export") {
        const saving = form.method === "post";
        startLoading(saving ? "Submitting…" : "Updating results…", saving ? "progress" : "skeleton");
        return;
    }
    event.preventDefault();
    const url = new URL(form.action);
    url.search = new URLSearchParams(new FormData(form));
    startLoading("Preparing Excel download…", "progress");
    try {
        const response = await fetch(url, { signal: AbortSignal.timeout(30000) });
        if (response.redirected) {
            location.assign(response.url);
            return;
        }
        if (!response.ok) throw new Error(response.status === 400
            ? "Select at least one column to download."
            : "Excel download failed. Try again.");
        const disposition = response.headers.get("Content-Disposition") || "";
        const filename = /filename="?([^";]+)"?/i.exec(disposition)?.[1] || "PH-Steels.xlsx";
        const file = URL.createObjectURL(await response.blob());
        const link = document.createElement("a");
        link.href = file;
        link.download = filename;
        link.click();
        setTimeout(() => URL.revokeObjectURL(file), 10000);
        stopLoading();
    } catch (error) {
        stopLoading();
        announcement.textContent = error.name === "TimeoutError" ? "The download timed out. Try again." : error.message;
    }
});
