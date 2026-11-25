import { expect, it, vi } from 'vitest';
import { page } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import ContentReport from '../ContentReport.svelte';

const targets: Array<'post' | 'comment' | 'review' | 'message'> = [
	'post',
	'comment',
	'review',
	'message'
];

it.each(targets)('submits a private %s report through the shared form', async (target) => {
	const onsubmit = vi.fn().mockResolvedValue({ reported: true });
	await render(ContentReport, { props: { target, limit: 2000, onsubmit } });
	await page.getByRole('button', { name: `Report ${target}`, exact: true }).click();
	const reason = page.getByRole('textbox', { name: `Reason for reporting this ${target}` });
	await expect.element(reason).toHaveAttribute('maxlength', '2000');
	await reason.fill('This content needs staff review.');
	await page.getByRole('button', { name: 'Send report', exact: true }).click();
	await expect.element(page.getByText(/Report received\./)).toBeVisible();
	expect(onsubmit).toHaveBeenCalledExactlyOnceWith('This content needs staff review.');
	await expect.element(reason).not.toBeInTheDocument();
});

it('retains the reason after failure and lets the person retry once', async () => {
	const onsubmit = vi
		.fn()
		.mockRejectedValueOnce(new Error('Service unavailable'))
		.mockResolvedValue({ reported: true });
	await render(ContentReport, { props: { target: 'review', limit: 2000, onsubmit } });
	await page.getByRole('button', { name: 'Report review', exact: true }).click();
	const reason = page.getByRole('textbox', { name: 'Reason for reporting this review' });
	await reason.fill('Keep this reason after a failed request.');
	await page.getByRole('button', { name: 'Send report', exact: true }).click();
	await expect.element(page.getByText(/Service unavailable/)).toBeVisible();
	await expect.element(reason).toHaveValue('Keep this reason after a failed request.');
	await page.getByRole('button', { name: 'Send report', exact: true }).click();
	await expect.element(page.getByText(/Report received\./)).toBeVisible();
	expect(onsubmit.mock.calls).toEqual([
		['Keep this reason after a failed request.'],
		['Keep this reason after a failed request.']
	]);
});

it('explains DM evidence disclosure before submission and prevents duplicate pending submits', async () => {
	const { promise, resolve } = Promise.withResolvers<void>();
	const onsubmit = vi.fn(() => promise);
	await render(ContentReport, {
		props: {
			target: 'message',
			limit: 2000,
			onsubmit,
			evidenceNotice:
				'The reported message will be shared with authorized staff, not the entire conversation.'
		}
	});
	await page.getByRole('button', { name: 'Report message', exact: true }).click();
	await expect
		.element(page.getByText('The reported message will be shared', { exact: false }))
		.toBeVisible();
	await page
		.getByRole('textbox', { name: 'Reason for reporting this message' })
		.fill('Private evidence');
	await page.getByRole('button', { name: 'Send report', exact: true }).click();
	await expect
		.element(page.getByRole('button', { name: 'Sending report…', exact: true }))
		.toBeDisabled();
	await expect
		.element(page.getByRole('button', { name: 'Cancel report', exact: true }))
		.toBeDisabled();
	expect(onsubmit).toHaveBeenCalledOnce();
	resolve();
	await expect.element(page.getByText(/Report received\./)).toBeVisible();
});
