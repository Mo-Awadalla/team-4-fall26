import { beforeEach, expect, it, vi } from 'vitest';
import { page } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import BoardPage from './BoardPage.svelte';
import { fetchBoardAccess, fetchBoardPosts, fetchBoardTags } from '../board';
import type * as BoardApi from '../board';
import type { BoardPost } from '../board';

vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/state', () => ({
	page: {
		url: new URL(
			'https://studyspot.test/board?q=quiet&subject=physics&university=NYU&spot=library&kind=question'
		)
	}
}));
vi.mock('$lib/board', async (importOriginal) => ({
	...(await importOriginal<typeof BoardApi>()),
	fetchBoardAccess: vi.fn(),
	fetchBoardPosts: vi.fn(),
	fetchBoardTags: vi.fn()
}));

function post(id: number, pinned = false): BoardPost {
	return {
		id,
		kind: 'question',
		is_pinned: pinned,
		title: `Study guide ${id}`,
		body: 'Quiet study recommendations.',
		tags: [],
		author: { kind: 'student', name: 'Student' },
		created_at: '2026-11-25T12:00:00Z',
		updated_at: '2026-11-25T12:00:00Z',
		comment_count: 0,
		can_edit: false,
		can_delete: false,
		can_report: false
	};
}

beforeEach(() => {
	vi.mocked(fetchBoardAccess)
		.mockReset()
		.mockResolvedValue({
			viewer: 'visitor',
			guest_access: false,
			create_kinds: [],
			can_comment: false,
			can_report: false,
			limits: { title: 160, body: 10000, comment: 3000, reason: 2000 }
		});
	vi.mocked(fetchBoardPosts).mockReset();
	vi.mocked(fetchBoardTags).mockReset().mockResolvedValue({ items: [] });
});

it.each([true, false])(
	'uses a composite cursor for a pinned=%s boundary and never renders duplicates',
	async (pinned) => {
		const first = post(10, pinned);
		const next = post(9);
		vi.mocked(fetchBoardPosts)
			.mockResolvedValueOnce({ items: [first], has_more: true })
			.mockResolvedValueOnce({ items: [first, next], has_more: false });
		render(BoardPage);
		await expect.element(page.getByRole('link', { name: first.title, exact: true })).toBeVisible();
		if (pinned)
			await expect.element(page.getByText('Pinned by staff', { exact: true })).toBeVisible();
		else
			await expect
				.element(page.getByText('Pinned by staff', { exact: true }))
				.not.toBeInTheDocument();
		await page.getByRole('button', { name: 'Load more posts', exact: true }).click();
		await expect.element(page.getByRole('link', { name: next.title, exact: true })).toBeVisible();
		expect(vi.mocked(fetchBoardPosts).mock.calls[1]).toEqual([
			{ q: 'quiet', subject: 'physics', university: 'NYU', spot: 'library', kind: 'question' },
			`${pinned ? 1 : 0}:10`
		]);
		expect(
			[...document.querySelectorAll('[data-post-id]')].map((element) =>
				element.getAttribute('data-post-id')
			)
		).toEqual(['10', '9']);
		await expect
			.element(page.getByRole('button', { name: 'Load more posts', exact: true }))
			.not.toBeInTheDocument();
	}
);
