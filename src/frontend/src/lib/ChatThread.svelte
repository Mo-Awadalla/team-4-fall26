<script lang="ts">
	import { Button } from '$lib/components/ui/button';
	import { Input } from '$lib/components/ui/input';
	import { onMount } from 'svelte';
	import MessageLink from './MessageLink.svelte';
	import { mergeMessages } from './history';
	import { communityRequest, reportMessage, type DirectMessage } from './communities';
	import ContentReport from './ContentReport.svelte';
	import MessageBody from './MessageBody.svelte';
	let {
		url,
		root,
		onclose,
		privateConversation = false
	}: {
		url: string;
		root: { id: number; content: string; deleted_at?: string | null; hidden_at?: string | null };
		onclose: () => void;
		privateConversation?: boolean;
	} = $props();
	type Reply = DirectMessage & { can_delete?: boolean };
	let shownRoot = $derived(root);
	let editing = $state<number | null>(null),
		draft = $state('');
	function change(item: Reply, method: 'PATCH' | 'DELETE') {
		const body = method === 'PATCH' ? { content: draft } : undefined;
		return enqueue(async () => {
			try {
				await communityRequest(url + '/' + item.id, method, body);
				if (!mounted) return;
				const fresh = await communityRequest<Reply>(url + '/' + item.id);
				if (!mounted) return;
				items = mergeMessages(items, [fresh]);
				editing = null;
				error = '';
			} catch (e) {
				error = e instanceof Error ? e.message : 'Message update failed';
			}
		});
	}
	let items = $state<Reply[]>([]),
		content = $state(''),
		error = $state(''),
		busy = $state(false),
		more = $state(false);
	let loading = Promise.resolve();
	let mounted = false;
	let pendingOperations = 0;
	let loadingEarlier = $state(false);
	function enqueue(operation: () => Promise<void>) {
		pendingOperations++;
		loading = loading
			.then(async () => {
				if (mounted) await operation();
			})
			.finally(() => pendingOperations--);
		return loading;
	}

	function load(older = false) {
		if (!mounted || (older && loadingEarlier)) return loading;
		if (older) loadingEarlier = true;
		return enqueue(async () => {
			try {
				shownRoot = await communityRequest<Reply>(url + '/' + root.id);
				if (!mounted) return;
				const page = await communityRequest<{ items: Reply[]; has_more: boolean }>(
					url + '?thread=' + root.id + (older && items.length ? '&before=' + items[0].id : '')
				);
				if (!mounted) return;
				if (older) {
					items = mergeMessages(items, page.items);
					more = page.has_more;
				} else {
					const first = page.items[0]?.id;
					const kept = first ? items.filter((i) => i.id < first) : [];
					const ids = kept.map((item) => item.id);
					const updates = [...page.items];
					for (let start = 0; start < ids.length; start += 250) {
						const snapshot = await communityRequest<{ items: Reply[] }>(url + '/snapshot', 'POST', {
							ids: ids.slice(start, start + 250)
						});
						if (!mounted) return;
						updates.push(...snapshot.items);
					}
					items = mergeMessages(kept, updates);
					if (!kept.length) more = page.has_more;
				}
				if (items.some((item) => item.id === editing && item.deleted_at)) {
					editing = null;
					draft = '';
				}
			} catch (e) {
				error = e instanceof Error ? e.message : 'Cannot load thread';
			} finally {
				if (older) loadingEarlier = false;
			}
		});
	}
	async function send() {
		if (busy || !content.trim()) return;
		busy = true;
		try {
			await communityRequest(url, 'POST', { content, thread: root.id });
			content = '';
			await load();
		} catch (e) {
			error = e instanceof Error ? e.message : 'Send failed';
		} finally {
			busy = false;
		}
	}
	onMount(() => {
		mounted = true;
		void load();
		const t = window.setInterval(() => {
			if (!document.hidden && pendingOperations === 0) void load();
		}, 3000);
		return () => {
			mounted = false;
			clearInterval(t);
		};
	});
</script>

<aside class="thread">
	<header>
		<strong>Thread</strong><Button variant="ghost" size="sm" onclick={onclose}>Close</Button>
	</header>
	<MessageBody
		content={shownRoot.deleted_at
			? shownRoot.hidden_at
				? 'Message hidden by staff'
				: 'Message deleted'
			: shownRoot.content}
	/>
	{#if !shownRoot.deleted_at}
		<ContentReport
			target="message"
			limit={2000}
			onsubmit={(reason) => reportMessage(url, root.id, reason)}
			evidenceNotice={privateConversation
				? "Only this message's text and author name will be shared with staff. Other messages and attachments will not be shared."
				: undefined}
		/>
	{/if}
	<hr />
	{#if more}<Button
			variant="ghost"
			size="sm"
			disabled={loadingEarlier}
			onclick={() => void load(true)}>Earlier replies</Button
		>{/if}
	{#each items as item (item.id)}<p><strong>{item.author_name}</strong></p>
		{#if !item.deleted_at && editing === item.id}<form
				onsubmit={(e) => {
					e.preventDefault();
					void change(item, 'PATCH');
				}}
			>
				<Input aria-label="Edit thread reply" bind:value={draft} maxlength={2000} /><Button
					variant="ghost"
					size="sm"
					type="submit"
					disabled={!draft.trim()}>Save</Button
				><Button variant="ghost" size="sm" type="button" onclick={() => (editing = null)}
					>Cancel</Button
				>
			</form>
		{:else}<MessageBody
				content={item.deleted_at
					? item.hidden_at
						? 'Message hidden by staff'
						: 'Message deleted'
					: item.content}
			/>{/if}
		{#if !item.deleted_at}<MessageLink id={item.id} />{#if item.mine}<Button
					variant="ghost"
					size="sm"
					onclick={() => {
						draft = item.content;
						editing = item.id;
					}}>Edit</Button
				>{/if}
			{#if item.mine || item.can_delete}<Button
					variant="ghost"
					size="sm"
					onclick={() => {
						if (confirm('Delete this reply?')) void change(item, 'DELETE');
					}}>Delete</Button
				>{/if}
			<ContentReport
				target="message"
				limit={2000}
				onsubmit={(reason) => reportMessage(url, item.id, reason)}
				evidenceNotice={privateConversation
					? "Only this message's text and author name will be shared with staff. Other messages and attachments will not be shared."
					: undefined}
			/>{/if}{:else}<p>Start the discussion.</p>{/each}
	<form
		onsubmit={(e) => {
			e.preventDefault();
			void send();
		}}
	>
		<Input aria-label="Thread reply" maxlength={2000} bind:value={content} /><Button
			variant="ghost"
			size="sm"
			type="submit"
			disabled={busy || !content.trim()}>Reply in thread</Button
		>
	</form>
	{#if error}<p role="alert">{error}</p>{/if}
</aside>

<style>
	.thread {
		background: var(--panel);
		border: 1px solid var(--line);
		padding: 1rem;
		position: absolute;
		inset: 0 0 0 auto;
		width: min(100%, 24rem);
		overflow: auto;
		z-index: 3;
		box-shadow: -4px 0 14px #0002;
	}
	header {
		display: flex;
		justify-content: space-between;
	}
</style>
