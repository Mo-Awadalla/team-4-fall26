import { afterEach, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-svelte';
import type { Seat } from '$lib/server/snapshot';
import SessionStages from './SessionStages.svelte';

const seat: Seat = {
	id: 'library-1',
	name: 'Jefferson Market Library',
	category: 'library',
	neighborhood: 'Greenwich Village',
	borough: 'Manhattan',
	subway_station: 'W 4 St-Wash Sq',
	subway_routes: 'A C E',
	subway_metres: 120
};

afterEach(() => {
	vi.restoreAllMocks();
});

it('loads StudySpot reviews when the phone section comes into view', async () => {
	const fetch = vi
		.spyOn(globalThis, 'fetch')
		.mockImplementation(async (input) =>
			String(input).endsWith('/reviews?limit=20')
				? Response.json({ items: [] })
				: new Response(null, { status: 503 })
		);
	render(SessionStages, { seats: [seat] });

	await expect
		.poll(() => fetch.mock.calls.map(([url]) => url))
		.toContain('/api/spots/library-1/reviews?limit=20');
	const urls = fetch.mock.calls.map(([url]) => url);
	expect(urls).toContain('/api/spots/library-1');
	expect(urls).not.toContain('/api/spots/library-1/google');
});
