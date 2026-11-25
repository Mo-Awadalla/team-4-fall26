<script lang="ts">
	import { onDestroy } from 'svelte';
	let {
		target,
		limit,
		onsubmit,
		evidenceNotice
	}: {
		target: 'post' | 'comment' | 'review' | 'message';
		limit: number;
		onsubmit: (reason: string) => Promise<unknown>;
		evidenceNotice?: string;
	} = $props();
	const id = $props.id();
	let open = $state(false);
	let reason = $state('');
	let saving = $state(false);
	let sent = $state(false);
	let error = $state('');
	let alive = true;
	onDestroy(() => (alive = false));

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (saving || !reason.trim()) return;
		saving = true;
		error = '';
		try {
			await onsubmit(reason);
			if (alive) {
				sent = true;
				open = false;
				reason = '';
			}
		} catch (cause) {
			if (alive) {
				const message = cause instanceof Error ? cause.message : 'The request failed.';
				error = `${message} Your reason is still here. Please try again.`;
			}
		} finally {
			if (alive) saving = false;
		}
	}
</script>

<div class="content-report">
	{#if sent}
		<p class="content-report-help" role="status">Report received. Only staff can review reports.</p>
	{:else}
		<button type="button" aria-expanded={open} aria-controls={id} onclick={() => (open = !open)}>
			Report {target}
		</button>
		{#if open}
			<form {id} class="content-report-form" aria-label={`Report ${target}`} onsubmit={submit}>
				<div class="content-report-field">
					<label for={`${id}-reason`}>Reason for reporting this {target}</label>
					<textarea
						id={`${id}-reason`}
						aria-describedby={`${id}-privacy`}
						bind:value={reason}
						maxlength={limit}
						rows="3"
						required
						disabled={saving}></textarea>
					<p id={`${id}-privacy`} class="content-report-help">
						Your report is private and visible only to authorized staff.
						{#if evidenceNotice}
							{evidenceNotice}{/if}
					</p>
				</div>
				{#if error}<p class="content-report-error" role="alert">{error}</p>{/if}
				<div class="content-report-actions">
					<button type="submit" disabled={saving || !reason.trim()}
						>{saving ? 'Sending report…' : 'Send report'}</button
					>
					<button type="button" disabled={saving} onclick={() => (open = false)}
						>Cancel report</button
					>
				</div>
			</form>
		{/if}
	{/if}
</div>

<style>
	.content-report {
		margin-top: 12px;
		color: var(--color-text, #242424);
		font-size: 14px;
		line-height: 1.55;
		overflow-wrap: anywhere;
	}

	.content-report-form {
		max-width: 620px;
		margin-top: 12px;
	}

	.content-report-field {
		display: grid;
		gap: 6px;
	}

	label {
		font-weight: 650;
	}

	button,
	textarea {
		font: inherit;
		color: inherit;
		background: white;
		border: 1px solid var(--color-border, #a4a4a4);
		border-radius: 8px;
	}

	button {
		min-height: 44px;
		padding: 9px 16px;
		font-weight: 650;
		cursor: pointer;
	}

	button:hover:not(:disabled) {
		background: #f7f7f7;
	}

	textarea {
		width: 100%;
		min-width: 0;
		padding: 10px 12px;
		border-color: #a4a4a4;
		resize: vertical;
	}

	button:focus-visible,
	textarea:focus-visible {
		outline: 3px solid var(--color-brand-hover, #b80935);
		outline-offset: 3px;
	}

	:disabled {
		opacity: 0.6;
		cursor: not-allowed;
	}

	.content-report-help {
		margin: 0;
		color: var(--color-muted, #595959);
		font-size: 13px;
		line-height: 1.6;
	}

	.content-report-error {
		margin: 16px 0;
		color: #a1122b;
	}

	.content-report-actions {
		display: flex;
		flex-wrap: wrap;
		gap: 10px;
		margin-top: 14px;
	}
</style>
