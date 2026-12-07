/**
 * A business deleting its listings from the account page.
 *
 * The session is a real one wired to a fake Auth0 client; the listing routes
 * are answered by a fake fetcher, so no request reaches a real API.
 */

import { page } from 'vitest/browser';
import { describe, expect, it } from 'vitest';
import { render } from 'vitest-browser-svelte';

import OwnedListings from './OwnedListings.svelte';
import type { OwnedListing } from './accounts';
import type { Account } from './contract';
import { Session, type AuthClient } from './session.svelte';

const CONFIG = { enabled: true, domain: 'x.auth0.com', client_id: 'spa', audience: 'api' };
const ACCOUNT: Account = {
	email: 'owner@grumpy.com',
	email_verified: true,
	username: '',
	account_type: 'business',
	business_name: 'Grumpy Coffee',
	created_at: '2026-10-27T12:00:00Z'
};
const SPOT: OwnedListing = {
	id: 'listing:grumpy',
	name: 'Grumpy Coffee',
	category: 'cafe',
	address: null,
	neighborhood: null,
	borough: 'Manhattan',
	latitude: 40.7,
	longitude: -74,
	university: null,
	operator: null,
	free_public_wifi: false,
	no_purchase_needed: false,
	subway_station: null,
	subway_routes: null,
	subway_metres: null,
	subway_step_free: null,
	nearby_spots: 0,
	outdoor_seating: false,
	indoor_seating: null,
	venue_wifi: null,
	opening_hours: null,
	listing_status: 'approved'
};
const OTHER: OwnedListing = { ...SPOT, id: 'listing:other', name: 'Other Cafe' };

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { 'content-type': 'application/json' }
	});
}

/** An API error envelope with `status`, as the backend sends it. */
function failure(status: number): Response {
	return json({ error: { code: 'error', message: 'Refused.' } }, status);
}

/**
 * A signed-in business session, and the listing routes it talks to.
 *
 * `GET /listings` answers `items`; `onDelete` answers each
 * `DELETE /listings/{id}`, `onPost` each `POST /listings` and `onPatch` each
 * `PATCH /listings/{id}`. As the API does, a new or changed listing comes back
 * pending approval. Every request the listing routes see is recorded as
 * `METHOD path`, and every body posted or patched is kept.
 */
async function setup({
	items = [SPOT, OTHER],
	onDelete = () => new Response(null, { status: 204 }),
	onPost = (body) => json({ ...SPOT, ...body, id: 'listing:new', listing_status: 'pending' }, 201),
	onPatch = (body) => json({ ...items[0], ...body, listing_status: 'pending' })
}: {
	items?: OwnedListing[];
	onDelete?: () => Promise<Response> | Response;
	onPost?: (body: Record<string, unknown>) => Response;
	onPatch?: (body: Record<string, unknown>) => Response;
} = {}) {
	const client = {
		checkSession: async () => {},
		isAuthenticated: async () => true,
		getTokenSilently: async () => `header.${btoa(JSON.stringify({ sub: 'auth0|owner' }))}.sig`,
		getIdTokenClaims: async () => ({ __raw: 'id-token' }),
		loginWithRedirect: async () => {},
		handleRedirectCallback: async () => ({}),
		logout: async () => {}
	} as unknown as AuthClient;
	const sessionFetcher = (async (input: RequestInfo | URL) =>
		String(input) === '/api/auth/config' ? json(CONFIG) : json(ACCOUNT)) as typeof fetch;
	const session = new Session({
		fetcher: sessionFetcher,
		createClient: async () => client,
		storage: null
	});
	await session.start();

	const requests: string[] = [];
	const headers: Headers[] = [];
	const posted: Record<string, unknown>[] = [];
	const patched: Record<string, unknown>[] = [];
	const fetcher = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
		const method = init.method ?? 'GET';
		requests.push(`${method} ${String(input)}`);
		headers.push(new Headers(init.headers));
		if (method === 'DELETE') return onDelete();
		if (method === 'POST') {
			const body = JSON.parse(String(init.body));
			posted.push(body);
			return onPost(body);
		}
		if (method === 'PATCH') {
			const body = JSON.parse(String(init.body));
			patched.push(body);
			return onPatch(body);
		}
		return json({ items });
	}) as typeof fetch;

	render(OwnedListings, { session, fetcher });
	await expect.element(page.getByRole('link', { name: new RegExp(items[0].name) })).toBeVisible();
	return { session, requests, headers, posted, patched };
}

const item = (name: string) => page.getByRole('listitem', { name });

describe('deleting a listing', () => {
	it('asks first, saying what else goes, and Cancel sends nothing', async () => {
		const { requests } = await setup();

		await item('Grumpy Coffee').getByRole('button', { name: 'Delete' }).click();

		await expect
			.element(page.getByText(/^Delete Grumpy Coffee\?/))
			.toHaveTextContent(
				'Delete Grumpy Coffee? This also deletes its reviews, the replies to them, and students’ saves of it, and cannot be undone.'
			);
		await page.getByRole('button', { name: 'Cancel' }).click();

		await expect.element(item('Grumpy Coffee')).toBeVisible();
		await expect.element(page.getByText(/^Delete Grumpy Coffee\?/)).not.toBeInTheDocument();
		expect(requests).toEqual(['GET /api/listings']);
	});

	it('removes it once the API confirms, and cannot be sent twice', async () => {
		const answer = Promise.withResolvers<Response>();
		const { requests, headers } = await setup({ onDelete: () => answer.promise });

		await item('Grumpy Coffee').getByRole('button', { name: 'Delete' }).click();
		await page.getByRole('button', { name: 'Confirm delete' }).click();

		const busy = page.getByRole('button', { name: 'Deleting…' });
		await expect.element(busy).toBeDisabled();
		await expect.element(item('Other Cafe').getByRole('button', { name: 'Delete' })).toBeDisabled();
		await busy.click({ force: true });

		answer.resolve(new Response(null, { status: 204 }));

		await expect.element(page.getByRole('status')).toHaveTextContent('Deleted Grumpy Coffee.');
		await expect.element(item('Grumpy Coffee')).not.toBeInTheDocument();
		await expect.element(item('Other Cafe')).toBeVisible();
		expect(requests).toEqual(['GET /api/listings', 'DELETE /api/listings/listing%3Agrumpy']);
		expect(headers[1].get('authorization')).toMatch(/^Bearer /);
	});

	it('drops a listing the API says is already gone', async () => {
		await setup({ onDelete: () => failure(404) });

		await item('Grumpy Coffee').getByRole('button', { name: 'Delete' }).click();
		await page.getByRole('button', { name: 'Confirm delete' }).click();

		await expect.element(page.getByRole('status')).toHaveTextContent('Already deleted.');
		await expect.element(item('Grumpy Coffee')).not.toBeInTheDocument();
	});

	it.each([
		['a server error', () => failure(500)],
		[
			'a network failure',
			() => {
				throw new TypeError('offline');
			}
		]
	])('keeps the list as it was after %s', async (_, answer) => {
		await setup({ onDelete: answer });

		await item('Grumpy Coffee').getByRole('button', { name: 'Delete' }).click();
		await page.getByRole('button', { name: 'Confirm delete' }).click();

		await expect
			.element(item('Grumpy Coffee').getByRole('alert'))
			.toHaveTextContent('Could not delete this listing. Please try again.');
		await expect.element(item('Other Cafe')).toBeVisible();
		await expect
			.element(item('Grumpy Coffee').getByRole('button', { name: 'Delete' }))
			.toBeEnabled();
	});

	it('signs out when the API refuses the credentials', async () => {
		const { session } = await setup({ onDelete: () => failure(401) });

		await item('Grumpy Coffee').getByRole('button', { name: 'Delete' }).click();
		await page.getByRole('button', { name: 'Confirm delete' }).click();

		await expect.poll(() => session.status).toBe('signed-out');
	});
});

/** Open the form and fill in what it needs, pasting the coordinates. */
async function fillForm(name: string): Promise<void> {
	await page.getByRole('button', { name: 'Add a listing' }).click();
	await page.getByRole('textbox', { name: 'Name', exact: true }).fill(name);
	await page.getByRole('combobox', { name: 'Borough' }).selectOptions('Brooklyn');
	await page.getByRole('textbox', { name: 'Coordinates' }).fill('40.6782, -73.9442');
	await page.getByRole('group', { name: 'Indoor seating' }).getByLabelText('Yes').click();
}

describe('adding a listing', () => {
	it('sends the draft and shows the new listing in name order', async () => {
		const { posted } = await setup();

		await fillForm('Midtown Beans');
		await page.getByRole('button', { name: 'Add listing' }).click();

		await expect
			.element(page.getByRole('status'))
			.toHaveTextContent('Added Midtown Beans. It will be public after staff approves it.');
		await expect.element(page.getByRole('form', { name: 'Add a listing' })).not.toBeInTheDocument();
		expect(posted).toEqual([
			{
				name: 'Midtown Beans',
				category: 'cafe',
				address: null,
				neighborhood: null,
				borough: 'Brooklyn',
				latitude: 40.6782,
				longitude: -73.9442,
				no_purchase_needed: false,
				indoor_seating: true,
				venue_wifi: null,
				opening_hours: null
			}
		]);
		await expect
			.element(
				item('Midtown Beans').getByText('Your listing will be public after staff approves it.')
			)
			.toBeVisible();
		await expect.element(page.getByRole('link', { name: /Midtown Beans/ })).not.toBeInTheDocument();
		await expect.element(item('Midtown Beans').getByRole('button', { name: 'Edit' })).toBeVisible();
		await expect
			.element(item('Midtown Beans').getByRole('button', { name: 'Delete' }))
			.toBeVisible();
		const names = page
			.getByRole('listitem')
			.elements()
			.map((li) => li.getAttribute('aria-label'));
		expect(names).toEqual(['Grumpy Coffee', 'Midtown Beans', 'Other Cafe']);
	});

	it('shows the API’s reason beside the field, keeping what was typed', async () => {
		await setup({
			onPost: () =>
				json(
					{
						error: {
							code: 'validation_error',
							message: 'The request could not be validated.',
							details: [{ field: 'body.name', message: 'Name is too long.', type: 'max_length' }]
						}
					},
					422
				)
		});

		await fillForm('Midtown Beans');
		await page.getByRole('button', { name: 'Add listing' }).click();

		await expect.element(page.getByText('Name is too long.')).toBeVisible();
		await expect
			.element(page.getByRole('textbox', { name: 'Name', exact: true }))
			.toHaveValue('Midtown Beans');
		await expect
			.element(page.getByRole('textbox', { name: 'Coordinates' }))
			.toHaveValue('40.6782, -73.9442');
	});

	it('keeps the form filled in when the request fails', async () => {
		await setup({
			onPost: () => {
				throw new TypeError('offline');
			}
		});

		await fillForm('Midtown Beans');
		await page.getByRole('button', { name: 'Add listing' }).click();

		await expect
			.element(page.getByRole('alert'))
			.toHaveTextContent('Could not add this listing. Please try again.');
		await expect
			.element(page.getByRole('textbox', { name: 'Name', exact: true }))
			.toHaveValue('Midtown Beans');
		await expect.element(page.getByRole('button', { name: 'Add listing' })).toBeEnabled();
		await expect.element(item('Midtown Beans')).not.toBeInTheDocument();
	});

	it('signs out when the API refuses the credentials', async () => {
		const { session } = await setup({ onPost: () => failure(401) });

		await fillForm('Midtown Beans');
		await page.getByRole('button', { name: 'Add listing' }).click();

		await expect.poll(() => session.status).toBe('signed-out');
	});
});

/** A listing stored outside the city box, as the API alone could have made it. */
const STRAY: OwnedListing = {
	...SPOT,
	id: 'listing:stray',
	name: 'Faraway Cafe',
	latitude: 51.50721234,
	longitude: -0.12761234
};

/** Open the edit form for `from`, rename it `to`, and save. */
async function rename(from: string, to: string): Promise<void> {
	await item(from).getByRole('button', { name: 'Edit' }).click();
	await page.getByRole('textbox', { name: 'Name', exact: true }).fill(to);
	await page.getByRole('button', { name: 'Save changes' }).click();
}

describe('editing a listing', () => {
	it('opens filled in, sends only what changed, and re-sorts the list', async () => {
		const { requests, patched } = await setup();

		await item('Grumpy Coffee').getByRole('button', { name: 'Edit' }).click();

		await expect.element(page.getByRole('heading', { name: 'Edit listing' })).toBeVisible();
		await expect
			.element(page.getByRole('textbox', { name: 'Name', exact: true }))
			.toHaveValue('Grumpy Coffee');
		await expect.element(page.getByRole('combobox', { name: 'Borough' })).toHaveValue('Manhattan');
		await expect
			.element(page.getByRole('textbox', { name: 'Coordinates' }))
			.toHaveValue('40.700000, -74.000000');

		await page.getByRole('textbox', { name: 'Name', exact: true }).fill('Zesty Coffee');
		await page.getByRole('button', { name: 'Save changes' }).click();

		await expect
			.element(page.getByRole('status'))
			.toHaveTextContent('Saved Zesty Coffee. It will be public after staff approves it.');
		await expect
			.element(
				item('Zesty Coffee').getByText('Your listing will be public after staff approves it.')
			)
			.toBeVisible();
		await expect.element(page.getByRole('link', { name: /Zesty Coffee/ })).not.toBeInTheDocument();
		await expect
			.element(page.getByRole('heading', { name: 'Edit listing' }))
			.not.toBeInTheDocument();
		expect(patched).toEqual([{ name: 'Zesty Coffee' }]);
		expect(requests).toEqual(['GET /api/listings', 'PATCH /api/listings/listing%3Agrumpy']);
		const names = page
			.getByRole('listitem')
			.elements()
			.map((li) => li.getAttribute('aria-label'));
		expect(names).toEqual(['Other Cafe', 'Zesty Coffee']);
	});

	it('sends nothing when nothing changed', async () => {
		const { requests } = await setup();

		await item('Grumpy Coffee').getByRole('button', { name: 'Edit' }).click();
		await page.getByRole('button', { name: 'Save changes' }).click();

		await expect.element(page.getByRole('status')).toHaveTextContent('No changes to save.');
		await expect
			.element(page.getByRole('heading', { name: 'Edit listing' }))
			.not.toBeInTheDocument();
		expect(requests).toEqual(['GET /api/listings']);
	});

	it('saves other changes to a listing whose stored coordinates are outside the city', async () => {
		const { patched } = await setup({ items: [STRAY, SPOT] });

		await rename('Faraway Cafe', 'Faraway Coffee');

		await expect
			.element(page.getByRole('status'))
			.toHaveTextContent('Saved Faraway Coffee. It will be public after staff approves it.');
		expect(patched).toEqual([{ name: 'Faraway Coffee' }]);
	});

	it('drops a listing the API says is gone', async () => {
		await setup({ onPatch: () => failure(404) });

		await rename('Grumpy Coffee', 'Zesty Coffee');

		await expect.element(page.getByRole('status')).toHaveTextContent('Already deleted.');
		await expect.element(item('Grumpy Coffee')).not.toBeInTheDocument();
	});

	it('shows the API’s reason beside the field, keeping what was typed', async () => {
		await setup({
			onPatch: () =>
				json(
					{
						error: {
							code: 'validation_error',
							message: 'The request could not be validated.',
							details: [{ field: 'body.name', message: 'Name is too long.', type: 'max_length' }]
						}
					},
					422
				)
		});

		await rename('Grumpy Coffee', 'Zesty Coffee');

		await expect.element(page.getByText('Name is too long.')).toBeVisible();
		await expect
			.element(page.getByRole('textbox', { name: 'Name', exact: true }))
			.toHaveValue('Zesty Coffee');
	});

	it.each([
		['a refusal', () => failure(403), 'Refused.'],
		[
			'a network failure',
			() => {
				throw new TypeError('offline');
			},
			'Could not save your changes. Please try again.'
		]
	])('keeps the form filled in after %s', async (_, onPatch, message) => {
		await setup({ onPatch });

		await rename('Grumpy Coffee', 'Zesty Coffee');

		await expect.element(page.getByRole('alert')).toHaveTextContent(message);
		await expect
			.element(page.getByRole('textbox', { name: 'Name', exact: true }))
			.toHaveValue('Zesty Coffee');
		await expect.element(page.getByRole('button', { name: 'Save changes' })).toBeEnabled();
	});

	it('signs out when the API refuses the credentials', async () => {
		const { session } = await setup({ onPatch: () => failure(401) });

		await rename('Grumpy Coffee', 'Zesty Coffee');

		await expect.poll(() => session.status).toBe('signed-out');
	});
});
