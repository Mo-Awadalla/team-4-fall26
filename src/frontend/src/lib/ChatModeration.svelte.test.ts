import { page } from 'vitest/browser';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-svelte';
import ChannelChat from './ChannelChat.svelte';
import DirectMessages from './DirectMessages.svelte';
import ChatThread from './ChatThread.svelte';
import type { Message } from './communities';
import type * as Communities from './communities';
import './chat-theme.css';

const { request } = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock('./communities', async (original) => ({
	...(await original<typeof Communities>()),
	communityRequest: request
}));

const original: Message = {
	id: 12,
	channel_id: 2,
	author_name: 'You',
	content: 'Original retained message',
	mine: true,
	can_delete: true,
	reply_to: null,
	created_at: '2026-11-25T12:00:00Z',
	edited_at: null,
	deleted_at: null,
	pinned_at: '2026-11-25T12:01:00Z',
	file_name: 'notes.txt',
	poll: { options: ['Morning', 'Evening'], counts: [0, 0], mine: null },
	reactions: [{ emoji: '☕', count: 1, me: false }]
};
const reply: Message = {
	...original,
	id: 13,
	author_name: 'Maya Chen',
	content: 'A reply that stays in place',
	mine: false,
	can_delete: false,
	reply_to: original.id,
	pinned_at: null,
	file_name: '',
	poll: null,
	reactions: []
};
const threadReply: Message = { ...reply, mine: true };
const hidden = (message: Message): Message => ({
	...message,
	content: '',
	deleted_at: '2026-11-25T12:02:00Z',
	hidden_at: '2026-11-25T12:02:00Z',
	pinned_at: null,
	file_name: '',
	poll: null,
	reactions: []
});
let rows: Message[];
let replies: Message[];

beforeEach(() => {
	rows = [original];
	replies = [threadReply];
	vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
	request.mockReset();
	request.mockImplementation(async (path: string) => {
		if (path.endsWith('/read')) return { last_read: 13 };
		if (path.endsWith('/presence')) return { typing: [], alerts: 'all', last_read: 13 };
		if (path.endsWith('/snapshot')) return { items: rows };
		if (path.includes('?after=')) return { items: [], has_more: false };
		if (path.includes('?thread=')) return { items: replies, has_more: false };
		if (path.endsWith('/messages/12')) return rows[0];
		if (path.endsWith('/pins') || path.includes('/search?'))
			return { items: rows.filter((message) => !message.deleted_at) };
		if (path.endsWith('/messages')) return { items: rows, has_more: false };
		return {};
	});
});
afterEach(() => {
	vi.useRealTimers();
	vi.restoreAllMocks();
});

async function refreshRows() {
	await vi.advanceTimersByTimeAsync(9000);
}

async function setup(surface: 'channel' | 'direct') {
	if (surface === 'channel') {
		await render(ChannelChat, {
			communityId: 1,
			channel: { id: 2, name: 'Study group', position: 0, archived: false },
			role: 'member',
			onShare: vi.fn(),
			onDirectMessage: vi.fn(),
			onMemberSelect: vi.fn()
		});
	} else {
		await render(DirectMessages, {
			conversation: { id: 7, other_name: 'Maya Chen', updated_at: original.created_at }
		});
	}
}

async function chooseAction(action: 'Reply' | 'Edit message') {
	await page.getByText(original.content, { exact: true }).first().hover();
	await page.getByRole('button', { name: 'Actions for message from you', exact: true }).click();
	await page
		.getByRole('dialog', { name: 'Message actions' })
		.getByRole('button', { name: action, exact: true })
		.click();
}

describe.each(['channel', 'direct'] as const)('%s staff-hidden messages', (surface) => {
	it('keeps distinct tombstones and reply structure without message controls', async () => {
		rows = [hidden(original), reply, { ...hidden(original), id: 14, hidden_at: null }];
		await setup(surface);
		await expect
			.element(page.getByText('Message hidden by staff', { exact: true }).first())
			.toBeVisible();
		expect(document.querySelector('#message-14')?.textContent).toContain('Message deleted');
		expect(document.querySelector('#message-12')?.textContent).toContain('Message hidden by staff');
		expect(document.querySelector('#message-13')?.textContent).toContain(
			'A reply that stays in place'
		);
		expect(document.querySelector('#message-13')?.textContent).toContain('Message hidden by staff');
		await expect.element(page.getByText(original.content, { exact: true })).not.toBeInTheDocument();
		await expect
			.element(page.getByRole('button', { name: 'Actions for message from you' }))
			.not.toBeInTheDocument();
		await expect
			.element(page.getByRole('button', { name: 'Open notes.txt' }))
			.not.toBeInTheDocument();
	});

	it('cancels an active edit on refresh and restores original controls after restoration', async () => {
		await setup(surface);
		await expect.element(page.getByText(original.content, { exact: true })).toBeVisible();
		await chooseAction('Edit message');
		const editor = page.getByRole('textbox', {
			name: surface === 'channel' ? 'Edit message' : 'Edit direct message',
			exact: true
		});
		await editor.fill('Unsaved private draft');
		rows = [hidden(original)];
		await refreshRows();
		await expect
			.poll(() => document.querySelector('#message-12')?.textContent)
			.toContain('Message hidden by staff');
		await expect.element(editor).not.toBeInTheDocument();
		await expect
			.element(page.getByText('Unsaved private draft', { exact: true }))
			.not.toBeInTheDocument();
		await expect
			.element(page.getByRole('button', { name: 'Open notes.txt' }))
			.not.toBeInTheDocument();
		await expect
			.element(page.getByRole('button', { name: 'Actions for message from you' }))
			.not.toBeInTheDocument();
		rows = [original];
		await refreshRows();
		await expect.element(page.getByText(original.content, { exact: true })).toBeVisible();
		await expect.element(page.getByRole('button', { name: 'Open notes.txt' })).toBeVisible();
		await expect
			.element(page.getByRole('button', { name: 'Actions for message from you' }))
			.toBeVisible();
	});

	it('masks both cached composer replies and inline reply previews on refresh', async () => {
		rows = [original, reply];
		await setup(surface);
		await expect.element(page.getByText(original.content, { exact: true }).first()).toBeVisible();
		await chooseAction('Reply');
		await expect.element(page.getByRole('button', { name: 'Cancel reply' })).toBeVisible();
		rows = [hidden(original), reply];
		await refreshRows();
		await expect.element(page.getByText(original.content, { exact: true })).not.toBeInTheDocument();
		expect(page.getByText('Message hidden by staff', { exact: false }).elements()).toHaveLength(3);
		await expect.element(page.getByRole('button', { name: 'Cancel reply' })).toBeVisible();
	});

	it.each(['pins', 'search'] as const)(
		'masks already loaded %s when a refreshed row is hidden',
		async (panel) => {
			await setup(surface);
			await expect.element(page.getByText(original.content, { exact: true })).toBeVisible();
			if (panel === 'pins') {
				await page.getByRole('button', { name: 'Pinned messages', exact: true }).click();
			} else {
				await page
					.getByRole('button', {
						name: surface === 'channel' ? 'Search messages' : 'Search conversation',
						exact: true
					})
					.click();
				await page.getByRole('textbox', { name: 'Keyword', exact: true }).fill('Original');
				await page.getByRole('button', { name: 'Search', exact: true }).click();
			}
			await expect.element(page.getByText(original.content, { exact: false }).last()).toBeVisible();
			rows = [hidden(original)];
			await refreshRows();
			await expect
				.element(page.getByText(original.content, { exact: false }))
				.not.toBeInTheDocument();
			await expect
				.element(page.getByText('Message hidden by staff', { exact: false }).last())
				.toBeVisible();
			rows = [original];
			await refreshRows();
			await expect.element(page.getByText(original.content, { exact: false }).last()).toBeVisible();
		}
	);
});

describe('thread moderation refreshes', () => {
	it('masks the starter and an actively edited reply without exposing reporting', async () => {
		await render(ChatThread, {
			url: '/dms/7/messages',
			root: original,
			privateConversation: true,
			onclose: vi.fn()
		});
		await expect.element(page.getByText(threadReply.content, { exact: true })).toBeVisible();
		await page.getByRole('button', { name: 'Edit', exact: true }).click();
		await page.getByRole('textbox', { name: 'Edit thread reply' }).fill('Unsent thread edit');
		rows = [hidden(original)];
		replies = [hidden(threadReply)];
		await refreshRows();
		await expect.element(page.getByText(original.content, { exact: true })).not.toBeInTheDocument();
		await expect
			.element(page.getByRole('textbox', { name: 'Edit thread reply' }))
			.not.toBeInTheDocument();
		expect(page.getByText('Message hidden by staff', { exact: true }).elements()).toHaveLength(2);
		await expect
			.element(page.getByRole('button', { name: 'Report message', exact: true }))
			.not.toBeInTheDocument();
		rows = [original];
		replies = [threadReply];
		await refreshRows();
		await expect.element(page.getByText(original.content, { exact: true })).toBeVisible();
		await expect.element(page.getByText(threadReply.content, { exact: true })).toBeVisible();
		expect(
			page.getByRole('button', { name: 'Report message', exact: true }).elements()
		).toHaveLength(2);
	});

	it('restores a hidden starter from its own existing refresh even with an older root prop', async () => {
		rows = [hidden(original)];
		replies = [];
		await render(ChatThread, {
			url: '/dms/7/messages',
			root: hidden(original),
			onclose: vi.fn()
		});
		await expect.element(page.getByText('Message hidden by staff', { exact: true })).toBeVisible();
		rows = [original];
		await refreshRows();
		await expect.element(page.getByText(original.content, { exact: true })).toBeVisible();
	});
});
