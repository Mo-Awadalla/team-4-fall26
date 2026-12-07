/**
 * The browser's view of the account routes.
 *
 * Kept apart from `api.ts` because these carry an access token and the spot
 * routes never do: nothing about searching should depend on being logged in.
 */

import { ApiError, isErrorEnvelope, type Fetcher } from './api';
import type {
	Account,
	AuthConfig,
	CompleteSignUp,
	ListingChanges,
	ListingDraft,
	StudySpot,
	UsernameCheck
} from './contract';

export type OwnedListing = StudySpot & { listing_status: 'pending' | 'approved' };

async function request<T>(path: string, init: RequestInit, fetcher: Fetcher): Promise<T> {
	let response: Response;
	try {
		response = await fetcher(path, {
			...init,
			headers: { accept: 'application/json', ...init.headers }
		});
	} catch {
		throw new ApiError('network_error', 'Could not reach the StudySpot API.', 0);
	}

	// Nothing to parse: a 204 carries no body, whichever method asked for it.
	if (response.status === 204) return undefined as T;

	let body: unknown;
	try {
		body = await response.json();
	} catch {
		throw new ApiError(
			'invalid_response',
			'The API returned a response that was not JSON.',
			response.status
		);
	}

	if (!response.ok) {
		if (isErrorEnvelope(body)) {
			throw new ApiError(
				body.error.code,
				body.error.message,
				response.status,
				body.error.details ?? []
			);
		}
		throw new ApiError('error', `The API returned ${response.status}.`, response.status);
	}

	return body as T;
}

/** Which Auth0 tenant to log in with, or that accounts are switched off. */
export function fetchAuthConfig(fetcher: Fetcher = globalThis.fetch): Promise<AuthConfig> {
	return request<AuthConfig>('/api/auth/config', {}, fetcher);
}

/**
 * What proves who is asking: the access token, and the ID token from the same
 * log-in when there is one. The API reads the email and whether Auth0 has
 * verified it from the ID token, which an access token does not carry.
 */
export type Credentials = { access: string; id?: string };

export function authenticatedRequest<T>(
	path: string,
	credentials: Credentials,
	options: { method?: 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE'; body?: unknown } = {},
	fetcher: Fetcher = globalThis.fetch
): Promise<T> {
	const { method, body } = options;
	const headers: Record<string, string> = { authorization: `Bearer ${credentials.access}` };
	if (credentials.id) headers['x-id-token'] = credentials.id;
	if (body !== undefined) headers['content-type'] = 'application/json';
	return request<T>(
		path,
		{
			method,
			headers,
			body: body === undefined ? undefined : JSON.stringify(body),
			cache: 'no-store'
		},
		fetcher
	);
}

/**
 * The account behind `credentials`.
 *
 * The first call after an Auth0 sign-up is also what creates it, so there is
 * no separate registration request to forget.
 */
export function fetchAccount(
	credentials: Credentials,
	fetcher: Fetcher = globalThis.fetch
): Promise<Account> {
	return authenticatedRequest<Account>('/api/account', credentials, {}, fetcher);
}

/** Finish sign-up by saying which kind of account this is. Allowed once. */
export function completeSignUp(
	credentials: Credentials,
	choice: CompleteSignUp,
	fetcher: Fetcher = globalThis.fetch
): Promise<Account> {
	return authenticatedRequest<Account>(
		'/api/account',
		credentials,
		{ method: 'POST', body: choice },
		fetcher
	);
}

export function listOwnedListings(
	credentials: Credentials,
	fetcher: Fetcher = globalThis.fetch
): Promise<{ items: OwnedListing[] }> {
	return authenticatedRequest('/api/listings', credentials, {}, fetcher);
}

/** Create a listing owned by the caller's business account; answers it, pending approval. */
export function createListing(
	credentials: Credentials,
	draft: ListingDraft,
	fetcher: Fetcher = globalThis.fetch
): Promise<OwnedListing> {
	return authenticatedRequest(
		'/api/listings',
		credentials,
		{ method: 'POST', body: draft },
		fetcher
	);
}

/** Change some fields of one of the caller's listings; answers the listing as it now is. */
export function updateListing(
	credentials: Credentials,
	id: string,
	changes: ListingChanges,
	fetcher: Fetcher = globalThis.fetch
): Promise<OwnedListing> {
	return authenticatedRequest(
		`/api/listings/${encodeURIComponent(id)}`,
		credentials,
		{ method: 'PATCH', body: changes },
		fetcher
	);
}

/**
 * Delete one of the caller's listings, with its reviews, their replies and
 * students' saves of it. A listing that is gone or not the caller's is a 404.
 */
export function deleteListing(
	credentials: Credentials,
	id: string,
	fetcher: Fetcher = globalThis.fetch
): Promise<void> {
	return authenticatedRequest(
		`/api/listings/${encodeURIComponent(id)}`,
		credentials,
		{ method: 'DELETE' },
		fetcher
	);
}

/** Whether a username is free, and if not, why, from `GET /usernames/{name}`. */
export function checkUsername(
	username: string,
	fetcher: Fetcher = globalThis.fetch
): Promise<UsernameCheck> {
	return request<UsernameCheck>(`/api/usernames/${encodeURIComponent(username)}`, {}, fetcher);
}

/** How an account is named in the header: the name its owner chose. */
export function displayName(account: Account): string {
	return account.business_name || account.username || account.email;
}
