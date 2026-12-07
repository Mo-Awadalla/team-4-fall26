import { resolve } from '$app/paths';
import { page } from 'vitest/browser';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-svelte';
import type { BoardAccess, BoardComment, BoardFilters, BoardPost } from '$lib/board';
import { session } from '$lib/session.svelte';
import BoardDetail from './BoardDetail.svelte';

const filters: BoardFilters = {
	q: 'study group',
	subject: 'Math',
	university: 'NYU',
	spot: 'facdb:bobst',
	kind: 'question'
};
const post: BoardPost = {
	id: 78,
	kind: 'question',
	title: 'Study group at Bobst',
	body: 'Meet upstairs.',
	tags: [],
	author: { kind: 'student', name: 'Ada' },
	created_at: '2026-11-25T12:00:00Z',
	updated_at: '2026-11-25T12:00:00Z',
	comment_count: 1,
	is_pinned: false,
	can_edit: false,
	can_delete: false,
	can_report: false
};
const comment: BoardComment = {
	id: 1,
	post_id: post.id,
	body: 'The existing comment.',
	author: { kind: 'student', name: 'Grace' },
	created_at: '2026-11-25T12:00:00Z',
	updated_at: '2026-11-25T12:00:00Z',
	can_edit: false,
	can_delete: false,
	can_report: false
};
const access: BoardAccess = {
	viewer: 'student',
	guest_access: false,
	create_kinds: ['question', 'information'],
	can_comment: true,
	can_report: false,
	limits: { title: 200, body: 10000, comment: 2000, reason: 1000 }
};

function json(body: unknown, status = 200) {
	return new Response(JSON.stringify(body), {
		status,
		headers: { 'content-type': 'application/json' }
	});
}

function failure(status: number) {
	return json(
		{
			error: {
				code: status === 404 ? 'not_found' : 'internal_error',
				message: 'The request could not be completed.',
				details: []
			}
		},
		status
	);
}

function showPost(viewer: BoardAccess | null = null) {
	return render(BoardDetail, {
		postId: post.id,
		access: viewer,
		filters,
		ondeleted: async () => {}
	});
}

beforeEach(() => {
	vi.spyOn(session, 'communityCredentials').mockReturnValue(null);
});

afterEach(() => {
	vi.restoreAllMocks();
	vi.unstubAllGlobals();
});

describe('board post availability', () => {
	it('shows a terminal missing-post message and preserves the filtered way back on 404', async () => {
		const fetcher = vi.fn(async () => failure(404));
		vi.stubGlobal('fetch', fetcher);

		showPost();

		await expect.element(page.getByRole('alert')).toHaveTextContent('This post no longer exists.');
		await expect
			.element(page.getByRole('heading', { name: 'This post no longer exists.', level: 1 }))
			.toBeVisible();
		await expect.element(page.getByRole('button', { name: 'Retry post' })).not.toBeInTheDocument();
		await expect.element(page.getByRole('article', { name: 'Board post' })).not.toBeInTheDocument();
		await expect.element(page.getByRole('heading', { name: 'Comments' })).not.toBeInTheDocument();
		await expect
			.element(page.getByRole('link', { name: 'Back to board' }))
			.toHaveAttribute(
				'href',
				resolve('/board?q=study+group&subject=Math&university=NYU&spot=facdb%3Abobst&kind=question')
			);
		expect(fetcher).toHaveBeenCalledOnce();
	});

	it('keeps retry available for a transient error and loads the post after recovery', async () => {
		const fetcher = vi.fn(async (input: RequestInfo | URL) => {
			if (String(input).includes('/comments')) return json({ items: [comment], has_more: false });
			return failure(500);
		});
		fetcher.mockImplementationOnce(async () => failure(500));
		fetcher.mockImplementationOnce(async () => json(post));
		vi.stubGlobal('fetch', fetcher);

		showPost();

		await expect
			.element(page.getByText('The request could not be completed.', { exact: true }))
			.toBeVisible();
		await page.getByRole('button', { name: 'Retry post' }).click();
		await expect.element(page.getByRole('heading', { name: post.title })).toBeVisible();
		await expect.element(page.getByText(comment.body, { exact: true })).toBeVisible();
		await expect.element(page.getByRole('alert')).not.toBeInTheDocument();
		await expect.element(page.getByRole('button', { name: 'Retry post' })).not.toBeInTheDocument();
		await expect.element(page.getByText('This post no longer exists.')).not.toBeInTheDocument();
	});

	it('removes the stale post and comments when a quiet reload discovers a 404', async () => {
		let postReads = 0;
		vi.stubGlobal(
			'fetch',
			vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
				if (String(input).includes('/comments')) {
					return init?.method === 'POST'
						? json({ ...comment, id: 2, body: 'The new comment.' }, 201)
						: json({ items: [comment], has_more: false });
				}
				return ++postReads === 1 ? json(post) : failure(404);
			})
		);

		showPost(access);

		await expect.element(page.getByRole('heading', { name: post.title })).toBeVisible();
		await expect.element(page.getByText(comment.body, { exact: true })).toBeVisible();
		await page.getByRole('textbox', { name: 'Your comment' }).fill('The new comment.');
		await page.getByRole('button', { name: 'Post comment', exact: true }).click();

		await expect.element(page.getByRole('alert')).toHaveTextContent('This post no longer exists.');
		await expect.element(page.getByRole('article', { name: 'Board post' })).not.toBeInTheDocument();
		await expect.element(page.getByRole('heading', { name: 'Comments' })).not.toBeInTheDocument();
		await expect.element(page.getByText(comment.body, { exact: true })).not.toBeInTheDocument();
		await expect
			.element(page.getByText('The new comment.', { exact: true }))
			.not.toBeInTheDocument();
		await expect.element(page.getByRole('button', { name: 'Retry post' })).not.toBeInTheDocument();
		expect(postReads).toBe(2);
	});
});
