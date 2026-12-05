import { expect, it } from 'vitest';
import { page } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import type { Seat } from '$lib/server/snapshot';
import BestSeats from './BestSeats.svelte';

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

it('offers no tab for a borough the snapshot left without seats', async () => {
	render(BestSeats, {
		boroughs: [
			{ borough: 'Manhattan', seats: [seat] },
			{ borough: 'Staten Island', seats: [] }
		]
	});

	await expect.element(page.getByRole('tab', { name: 'Manhattan' })).toBeInTheDocument();
	expect(page.getByRole('tab').elements()).toHaveLength(1);
});
