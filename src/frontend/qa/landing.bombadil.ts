// Explore the homepage with Bombadil's default actions and properties, plus
// the search hero's own invariants. Writes nothing: no account, no posting.
import { always, eventually, now } from '@antithesishq/bombadil';
import { actions, extract } from '@antithesishq/bombadil/browser';
export * from '@antithesishq/bombadil/browser/defaults';

const onHome = extract(({ window }) => window.location.pathname === '/');

// The defaults follow links to other pages; come back so the run keeps
// testing the homepage rather than wandering the rest of the site.
export const returnHome = actions(() => (onHome.current ? [] : ['Back']));

const fits = extract(
	({ document, window }) => document.documentElement.scrollWidth <= window.innerWidth + 1
);
export const fitsViewport = always(() => fits.current);

/** The Filters button says the truth about whether its menu is open. */
const filterToggle = extract(({ document }) => {
	const toggle = document.querySelector('.filters-toggle');
	const menu = document.getElementById('search-filters');
	if (!toggle || !menu) return true;
	return (toggle.getAttribute('aria-expanded') === 'true') === !menu.hidden;
});
export const filterToggleMatchesMenu = always(() => filterToggle.current);

/** The backend is up for this run, so a search must never end in an error. */
const searchError = extract(
	({ document }) => document.querySelector('.search-stage .status.error')?.textContent ?? null
);
export const noSearchErrors = always(() => searchError.current === null);

/** "Searching…" always gives way to an answer. */
const searching = extract(({ document }) =>
	Array.from(document.querySelectorAll('.search-stage .status')).some(
		(status) => status.textContent?.trim() === 'Searching…'
	)
);
export const searchesSettle = always(
	now(() => searching.current).implies(eventually(() => !searching.current).within(5, 'seconds'))
);

/**
 * The heading stays on the homepage whatever state the search is in. "Soon"
 * rather than "now": on Back, SvelteKit changes the URL a frame before it
 * swaps the previous page out.
 */
const heading = extract(({ document }) => document.getElementById('hero-title') !== null);
export const heroHeadingPresent = always(
	now(() => onHome.current).implies(eventually(() => heading.current).within(2, 'seconds'))
);
