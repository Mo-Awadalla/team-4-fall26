import { page } from 'vitest/browser';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-svelte';
import ChannelChat from './ChannelChat.svelte';
import DirectMessages from './DirectMessages.svelte';
import ChatThread from './ChatThread.svelte';
import type { DirectMessage, Message } from './communities';
import type * as Communities from './communities';
import './chat-theme.css';

const { request } = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock('./communities', async (original) => ({
	...(await original<typeof Communities>()),
	communityRequest: request,
	reportMessage: (url: string, id: number, reason: string) =>
		request(`${url}/${id}/reports`, 'POST', { reason })
}));

const selected: Message = {
	id: 12,
	channel_id: 2,
	author_name: 'Maya Chen',
	content: 'Selected message',
	mine: false,
	can_delete: false,
	reply_to: null,
	created_at: '2026-11-25T12:00:00Z',
	edited_at: null,
	deleted_at: null,
	pinned_at: null,
	reactions: []
};
const other: DirectMessage = { ...selected, id: 13, content: 'Unrelated message' };

beforeEach(() => {
	request.mockReset();
	request.mockImplementation(async (path: string) => {
		if (path.endsWith('/reports')) return { reported: true };
		if (path.endsWith('/read')) return { last_read: 13 };
		if (path.endsWith('/presence')) return { typing: [], alerts: 'all', last_read: 13 };
		if (path.endsWith('/snapshot')) return { items: [selected, other] };
		if (path.includes('?after=')) return { items: [], has_more: false };
		if (path.includes('?thread=')) return { items: [other], has_more: false };
		if (path.endsWith('/messages/12')) return selected;
		if (path.endsWith('/messages')) return { items: [selected, other], has_more: false };
		return {};
	});
});

async function submitReport(reason = 'Targeted harassment') {
	await page.getByRole('textbox', { name: 'Reason for reporting this message' }).fill(reason);
	await page.getByRole('button', { name: 'Send report', exact: true }).click();
}

async function openMessageReport() {
	await page.getByText('Selected message', { exact: true }).hover();
	await page.getByRole('button', { name: 'Actions for message from Maya Chen' }).first().click();
	await page
		.getByRole('dialog', { name: 'Message actions' })
		.getByRole('button', { name: 'Report message', exact: true })
		.click();
}

describe('chat reports', () => {
	it('lets a channel visitor with message access report exactly the selected message', async () => {
		await render(ChannelChat, {
			communityId: 1,
			channel: { id: 2, name: 'Study group', position: 0, archived: false },
			role: 'member',
			onShare: vi.fn(),
			onDirectMessage: vi.fn(),
			onMemberSelect: vi.fn()
		});
		await expect.element(page.getByText('Selected message', { exact: true })).toBeVisible();
		await openMessageReport();
		await submitReport();
		await expect
			.element(page.getByText('Report received. Only staff can review reports.'))
			.toBeVisible();
		expect(request).toHaveBeenCalledWith('/communities/1/channels/2/messages/12/reports', 'POST', {
			reason: 'Targeted harassment'
		});
	});

	it('explains selected-message disclosure before a direct-message report is sent', async () => {
		await page.viewport(390, 844);
		await render(DirectMessages, {
			conversation: { id: 7, other_name: 'Maya Chen', updated_at: selected.created_at }
		});
		await expect.element(page.getByText('Selected message', { exact: true })).toBeVisible();
		await openMessageReport();
		await expect
			.element(
				page.getByText(
					/Only this message's text and author name will be shared with staff\. Other messages and attachments will not be shared\./
				)
			)
			.toBeVisible();
		await submitReport();
		expect(request).toHaveBeenCalledWith('/dms/7/messages/12/reports', 'POST', {
			reason: 'Targeted harassment'
		});
	});

	it('keeps the reason available after failure and retries without changing the selected message', async () => {
		await render(DirectMessages, {
			conversation: { id: 7, other_name: 'Maya Chen', updated_at: selected.created_at }
		});
		await expect.element(page.getByText('Selected message', { exact: true })).toBeVisible();
		await openMessageReport();
		const respond = request.getMockImplementation()!;
		let interrupted = false;
		request.mockImplementation(async (path: string, ...args: unknown[]) => {
			if (path.endsWith('/reports') && !interrupted) {
				interrupted = true;
				throw new Error('Connection interrupted.');
			}
			return respond(path, ...args);
		});
		await submitReport('Please review this threat');
		await expect.element(page.getByText(/Connection interrupted\./)).toBeVisible();
		await expect
			.element(page.getByRole('textbox', { name: 'Reason for reporting this message' }))
			.toHaveValue('Please review this threat');
		await page.getByRole('button', { name: 'Send report', exact: true }).click();
		await expect
			.element(page.getByText('Report received. Only staff can review reports.'))
			.toBeVisible();
		expect(request.mock.calls.filter(([path]) => path.endsWith('/reports'))).toEqual([
			['/dms/7/messages/12/reports', 'POST', { reason: 'Please review this threat' }],
			['/dms/7/messages/12/reports', 'POST', { reason: 'Please review this threat' }]
		]);
	});

	it('reports a thread reply without including its starter or other messages', async () => {
		await render(ChatThread, {
			url: '/dms/7/messages',
			root: selected,
			privateConversation: true,
			onclose: vi.fn()
		});
		await expect.element(page.getByText('Unrelated message', { exact: true })).toBeVisible();
		await page.getByRole('button', { name: 'Report message', exact: true }).nth(1).click();
		await submitReport('Review this reply');
		expect(request).toHaveBeenCalledWith('/dms/7/messages/13/reports', 'POST', {
			reason: 'Review this reply'
		});
	});

	it('does not offer reporting for a tombstone', async () => {
		const respond = request.getMockImplementation()!;
		request.mockImplementation(async (path: string, ...args: unknown[]) =>
			path.endsWith('/messages')
				? {
						items: [{ ...selected, content: '', deleted_at: selected.created_at }],
						has_more: false
					}
				: respond(path, ...args)
		);
		await render(DirectMessages, {
			conversation: { id: 7, other_name: 'Maya Chen', updated_at: selected.created_at }
		});
		await expect.element(page.getByText('Message deleted', { exact: true })).toBeVisible();
		await expect
			.element(page.getByRole('button', { name: 'Actions for message from Maya Chen' }))
			.not.toBeInTheDocument();
	});
});
