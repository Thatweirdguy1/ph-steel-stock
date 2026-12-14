const hero = document.querySelector(".register-hero");
const scene = hero.querySelector(".hero-scene");
const canTilt = matchMedia("(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)");
let pendingFrame;

function resetHero() {
    cancelAnimationFrame(pendingFrame);
    scene.style.removeProperty("--tilt-x");
    scene.style.removeProperty("--tilt-y");
    scene.style.removeProperty("--drift-x");
    hero.classList.remove("hero-tracking");
}

hero.addEventListener("pointermove", (event) => {
    if (!canTilt.matches || event.pointerType === "touch") return;
    cancelAnimationFrame(pendingFrame);
    pendingFrame = requestAnimationFrame(() => {
        const bounds = hero.getBoundingClientRect();
        const x = (event.clientX - bounds.left) / bounds.width - 0.5;
        const y = (event.clientY - bounds.top) / bounds.height - 0.5;
        hero.classList.add("hero-tracking");
        scene.style.setProperty("--tilt-x", `${-y * 8}deg`);
        scene.style.setProperty("--tilt-y", `${x * 10}deg`);
        scene.style.setProperty("--drift-x", `${x * 24}px`);
    });
});
hero.addEventListener("pointerleave", resetHero);
hero.addEventListener("pointercancel", resetHero);
canTilt.addEventListener("change", resetHero);
window.addEventListener("pagehide", resetHero);

const registerTable = document.querySelector(".register-glass .register-table");
if (registerTable) {
    const updateHeader = () => registerTable.classList.toggle("is-scrolled", registerTable.scrollTop > 4);
    registerTable.addEventListener("scroll", updateHeader, { passive: true });
    window.addEventListener("pageshow", updateHeader);
    updateHeader();
}
