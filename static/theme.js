const themeRoot = document.documentElement;
const themeKey = "ph-steels-theme";
try {
    if (localStorage.getItem(themeKey) === "dark") themeRoot.dataset.theme = "dark";
} catch {
    // The toggle still works for this page when browser storage is unavailable.
}

document.addEventListener("DOMContentLoaded", () => {
    const toggle = document.querySelector(".theme-toggle");
    toggle.setAttribute("aria-pressed", String(themeRoot.dataset.theme === "dark"));
    toggle.hidden = false;
    toggle.addEventListener("click", () => {
        const dark = themeRoot.dataset.theme !== "dark";
        themeRoot.dataset.theme = dark ? "dark" : "light";
        toggle.setAttribute("aria-pressed", String(dark));
        try {
            localStorage.setItem(themeKey, themeRoot.dataset.theme);
        } catch {
            // The current page already has the selected theme.
        }
    });
});
