import { page } from 'vitest/browser';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-svelte';
import ChatThread from './ChatThread.svelte';
import type { DirectMessage } from './communities';
import type * as Communities from './communities';
import './chat-theme.css';

const { request } = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock('./communities', async (original) => ({
	...(await original<typeof Communities>()),
	communityRequest: request
}));

const url = '/dms/7/messages';
const reply = (id: number, content = `Reply ${id}`, mine = false): DirectMessage => ({
	id,
	author_name: mine ? 'You' : 'Maya Chen',
	content,
	mine,
	reply_to: 5,
	created_at: '2026-11-25T12:00:00Z',
	edited_at: null,
	deleted_at: null
});
const root = { ...reply(5, 'Thread starter'), reply_to: null };
const original = reply(10, 'Original earlier reply', true);
const unrelated = reply(11, 'Unrelated earlier reply');
const latest = reply(300, 'Latest thread reply');
const hidden = (item: DirectMessage): DirectMessage => ({
	...item,
	content: '',
	deleted_at: '2026-11-25T12:02:00Z',
	hidden_at: '2026-11-25T12:02:00Z'
});
type ReplyPage = { items: DirectMessage[]; has_more: boolean };
let latestPage: ReplyPage;
let earlierPages: Map<number, ReplyPage>;
let rows: Map<number, DirectMessage>;
let snapshots: number[][];

beforeEach(() => {
	latestPage = { items: [latest], has_more: true };
	earlierPages = new Map([
		[latest.id, { items: [original, unrelated], has_more: true }],
		[original.id, { items: [reply(6, 'Oldest thread reply')], has_more: false }]
	]);
	rows = new Map([original, unrelated, latest].map((item) => [item.id, item]));
	snapshots = [];
	vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
	request.mockReset();
	request.mockImplementation(async (path: string, method = 'GET', body?: { ids: number[] }) => {
		if (path === `${url}/snapshot`) {
			if (method !== 'POST' || !body || body.ids.length > 250) {
				throw new Error('Snapshot requires POST with at most 250 reply IDs');
			}
			snapshots.push(body.ids);
			return { items: body.ids.flatMap((id) => rows.get(id) ?? []) };
		}
		if (path === `${url}/${root.id}`) return root;
		if (path === `${url}?thread=${root.id}`) return latestPage;
		const before = new URL(path, 'https://studyspot.test').searchParams.get('before');
		if (before) {
			const result = earlierPages.get(Number(before));
			if (result) return result;
		}
		throw new Error(`Unexpected thread request ${method} ${path}`);
	});
});

afterEach(() => {
	vi.useRealTimers();
	vi.restoreAllMocks();
});

async function openThread() {
	await render(ChatThread, { url, root, onclose: vi.fn() });
	await expect.element(page.getByText(latest.content, { exact: true })).toBeVisible();
}

async function refreshThread() {
	await vi.advanceTimersByTimeAsync(3000);
}

describe('retained earlier thread replies', () => {
	it('masks a staff-hidden earlier reply and its controls without losing replies or pagination', async () => {
		await openThread();
		await page.getByRole('button', { name: 'Earlier replies', exact: true }).click();
		await expect.element(page.getByText(original.content, { exact: true })).toBeVisible();
		await page.getByRole('button', { name: 'Edit', exact: true }).click();
		await page.getByRole('textbox', { name: 'Edit thread reply' }).fill('Unsent earlier edit');

		rows.set(original.id, hidden(original));
		await refreshThread();

		await expect.element(page.getByText('Message hidden by staff', { exact: true })).toBeVisible();
		await expect.element(page.getByText(original.content, { exact: true })).not.toBeInTheDocument();
		await expect
			.element(page.getByRole('textbox', { name: 'Edit thread reply' }))
			.not.toBeInTheDocument();
		await expect
			.element(page.getByRole('button', { name: 'Edit', exact: true }))
			.not.toBeInTheDocument();
		await expect
			.element(page.getByRole('button', { name: 'Delete', exact: true }))
			.not.toBeInTheDocument();
		await expect.element(page.getByText(unrelated.content, { exact: true })).toBeVisible();
		await expect.element(page.getByText(latest.content, { exact: true })).toBeVisible();
		expect(
			page.getByRole('button', { name: 'Report message', exact: true }).elements()
		).toHaveLength(3);

		await page.getByRole('button', { name: 'Earlier replies', exact: true }).click();
		await expect.element(page.getByText('Oldest thread reply', { exact: true })).toBeVisible();
		await expect
			.element(page.getByRole('button', { name: 'Earlier replies', exact: true }))
			.not.toBeInTheDocument();
	});

	it('refreshes more than 250 earlier replies through bounded snapshot requests', async () => {
		const retained = Array.from({ length: 251 }, (_, index) => reply(index + 10));
		rows = new Map([...retained, latest].map((item) => [item.id, item]));
		earlierPages = new Map();
		for (let end = retained.length; end > 0; end -= 50) {
			earlierPages.set(end === retained.length ? latest.id : retained[end].id, {
				items: retained.slice(Math.max(0, end - 50), end),
				has_more: end > 50
			});
		}
		await openThread();
		for (let end = retained.length; end > 0; end -= 50) {
			await page.getByRole('button', { name: 'Earlier replies', exact: true }).click();
			await expect
				.element(page.getByText(retained[Math.max(0, end - 50)].content, { exact: true }))
				.toBeInTheDocument();
		}

		rows.set(retained[0].id, hidden(retained[0]));
		rows.set(retained[250].id, hidden(retained[250]));
		await refreshThread();

		await expect
			.element(page.getByText(retained[0].content, { exact: true }))
			.not.toBeInTheDocument();
		await expect
			.element(page.getByText(retained[250].content, { exact: true }))
			.not.toBeInTheDocument();
		expect(page.getByText('Message hidden by staff', { exact: true }).elements()).toHaveLength(2);
		await expect
			.element(page.getByText(retained[125].content, { exact: true }))
			.toBeInTheDocument();
		await expect.element(page.getByText(latest.content, { exact: true })).toBeInTheDocument();
		expect(snapshots.length).toBeGreaterThan(1);
		expect(snapshots.every((ids) => ids.length <= 250)).toBe(true);
		expect(new Set(snapshots.flat())).toEqual(new Set(retained.map((item) => item.id)));
		await expect
			.element(page.getByRole('button', { name: 'Earlier replies', exact: true }))
			.not.toBeInTheDocument();
	});

	it('does not revive a hidden reply or drop another older page when refreshes overlap', async () => {
		await openThread();
		await page.getByRole('button', { name: 'Earlier replies', exact: true }).click();
		await expect.element(page.getByText(original.content, { exact: true })).toBeVisible();
		const respond = request.getMockImplementation()!;
		const { promise: staleSnapshot, resolve: release } = Promise.withResolvers<{
			items: DirectMessage[];
		}>();
		let held = false;
		request.mockImplementation((path: string, method?: string, body?: { ids: number[] }) => {
			if (path === `${url}/snapshot` && !held) {
				held = true;
				return staleSnapshot;
			}
			return respond(path, method, body);
		});
		await refreshThread();
		expect(held).toBe(true);
		await page.getByRole('button', { name: 'Earlier replies', exact: true }).click();
		rows.set(original.id, hidden(original));
		latestPage = { items: [latest, reply(301, 'New thread reply')], has_more: true };
		await vi.advanceTimersByTimeAsync(9000);
		release({ items: [original, unrelated] });
		await expect.element(page.getByText('Oldest thread reply', { exact: true })).toBeVisible();
		await expect
			.element(page.getByText('New thread reply', { exact: true }))
			.not.toBeInTheDocument();
		await refreshThread();

		await expect.element(page.getByText('Message hidden by staff', { exact: true })).toBeVisible();
		await expect.element(page.getByText(original.content, { exact: true })).not.toBeInTheDocument();
		await expect.element(page.getByText(unrelated.content, { exact: true })).toBeVisible();
		await expect.element(page.getByText('New thread reply', { exact: true })).toBeVisible();
		await expect
			.element(page.getByRole('button', { name: 'Earlier replies', exact: true }))
			.not.toBeInTheDocument();
	});

	it('does not overwrite a saved earlier reply with a stale refresh', async () => {
		await openThread();
		await page.getByRole('button', { name: 'Earlier replies', exact: true }).click();
		await expect.element(page.getByText(original.content, { exact: true })).toBeVisible();
		const respond = request.getMockImplementation()!;
		const { promise: staleSnapshot, resolve: release } = Promise.withResolvers<{
			items: DirectMessage[];
		}>();
		const edited = { ...original, content: 'Saved earlier edit' };
		request.mockImplementation((path: string, method?: string, body?: { ids: number[] }) => {
			if (path === `${url}/snapshot`) return staleSnapshot;
			if (path === `${url}/${original.id}`) {
				if (method === 'PATCH') rows.set(edited.id, edited);
				return Promise.resolve(rows.get(edited.id));
			}
			return respond(path, method, body);
		});
		await refreshThread();
		await page.getByRole('button', { name: 'Edit', exact: true }).click();
		await page.getByRole('textbox', { name: 'Edit thread reply' }).fill(edited.content);
		await page.getByRole('button', { name: 'Save', exact: true }).click();
		await vi.advanceTimersByTimeAsync(0);
		release({ items: [original, unrelated] });
		await expect.element(page.getByText(edited.content, { exact: true })).toBeVisible();
		await expect.element(page.getByText(original.content, { exact: true })).not.toBeInTheDocument();
	});

	it('keeps retained replies on a failed snapshot and refreshes them on the next interval', async () => {
		await openThread();
		await page.getByRole('button', { name: 'Earlier replies', exact: true }).click();
		await expect.element(page.getByText(original.content, { exact: true })).toBeVisible();
		const respond = request.getMockImplementation()!;
		let fail = true;
		request.mockImplementation((path: string, method?: string, body?: { ids: number[] }) => {
			if (path === `${url}/snapshot` && fail) {
				fail = false;
				throw new Error('Snapshot temporarily unavailable');
			}
			return respond(path, method, body);
		});
		rows.set(original.id, hidden(original));
		await refreshThread();

		await expect
			.element(page.getByRole('alert'))
			.toHaveTextContent('Snapshot temporarily unavailable');
		await expect.element(page.getByText(original.content, { exact: true })).toBeVisible();
		await expect.element(page.getByText(unrelated.content, { exact: true })).toBeVisible();
		await refreshThread();

		await expect.element(page.getByText('Message hidden by staff', { exact: true })).toBeVisible();
		await expect.element(page.getByText(original.content, { exact: true })).not.toBeInTheDocument();
		await expect.element(page.getByText(unrelated.content, { exact: true })).toBeVisible();
		await expect
			.element(page.getByRole('button', { name: 'Earlier replies', exact: true }))
			.toBeVisible();
	});

	it('preserves the empty thread state and loads the first reply on refresh', async () => {
		latestPage = { items: [], has_more: false };
		await render(ChatThread, { url, root, onclose: vi.fn() });
		await expect.element(page.getByText('Start the discussion.', { exact: true })).toBeVisible();
		await expect
			.element(page.getByRole('button', { name: 'Earlier replies', exact: true }))
			.not.toBeInTheDocument();
		expect(snapshots).toEqual([]);

		latestPage = { items: [latest], has_more: false };
		await refreshThread();

		await expect.element(page.getByText(latest.content, { exact: true })).toBeVisible();
		await expect
			.element(page.getByText('Start the discussion.', { exact: true }))
			.not.toBeInTheDocument();
		expect(snapshots).toEqual([]);
	});
});
