function updateNextUnresolvedLinks() {
    const top = document.getElementById('next-unresolved-group-top');
    const bottom = document.getElementById('next-unresolved-group-bottom');
    if (!top || !bottom) return;

    const groups = JSON.parse(top.dataset.unresolvedGroups);
    const page = Number(top.dataset.page);
    const pageSize = Number(top.dataset.pageSize);
    const heading = document.getElementById(window.location.hash.slice(1));
    const match = heading?.id.match(/^duplicate-group-heading-(\d+)$/);
    const current = match ? Number(match[1]) : null;
    const after = current ?? (page - 1) * pageSize;
    const target = groups.find(group => group > after) ?? groups[0];

    for (const control of [top, bottom]) {
        control.hidden = target === undefined;
        if (!control.hidden) {
            const targetPage = Math.ceil(target / pageSize);
            const fragment = `#duplicate-group-heading-${target}`;
            control.querySelector('a').href = targetPage === page
                ? fragment
                : `?page=${targetPage}${fragment}`;
        }
    }
}

window.addEventListener('hashchange', updateNextUnresolvedLinks);
updateNextUnresolvedLinks();
