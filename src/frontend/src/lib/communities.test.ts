import { afterEach, describe, expect, it, vi } from 'vitest';
import { communityRequest } from './communities';

vi.mock('./session.svelte', () => ({
	session: { communityCredentials: () => null }
}));

afterEach(() => vi.unstubAllGlobals());

describe('community request errors', () => {
	it('preserves the HTTP status and existing API message', async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn(
				async () =>
					new Response(
						JSON.stringify({
							error: { code: 'not_found', message: 'The request could not be completed.' }
						}),
						{ status: 404 }
					)
			)
		);

		await expect(communityRequest('/board/posts/78')).rejects.toMatchObject({
			name: 'ApiError',
			code: 'not_found',
			message: 'The request could not be completed.',
			status: 404
		});
	});

	it.each([401, 403])('keeps the sign-in message for unauthorized HTTP %s', async (status) => {
		vi.stubGlobal(
			'fetch',
			vi.fn(
				async () =>
					new Response(
						JSON.stringify({
							error: { code: 'unauthorized', message: 'Unauthorized.' }
						}),
						{ status }
					)
			)
		);

		await expect(communityRequest('/board/posts/78')).rejects.toMatchObject({
			name: 'ApiError',
			code: 'unauthorized',
			message: 'Sign in to your StudySpot account to continue.',
			status
		});
	});

	it('retains the status and existing fallback for a non-JSON response', async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn(async () => new Response('Bad gateway', { status: 502 }))
		);

		await expect(communityRequest('/board/posts/78')).rejects.toMatchObject({
			name: 'ApiError',
			code: 'error',
			message: 'Request failed (502).',
			status: 502
		});
	});
});
