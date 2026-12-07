<script lang="ts">
	import Attachment from './Attachment.svelte';
	import Ballot from './Ballot.svelte';
	import { communityRequest, type DirectMessage, type Poll } from './communities';
	import MessageBody from './MessageBody.svelte';
	let { url, loaded }: { url: string; loaded: { id: number }[] } = $props();
	let linked = $state<DirectMessage | null>(null);
	let applyVote = $state<(poll: Poll) => void>(() => {});
	let error = $state('');
	let visibleTarget = $derived(
		linked && loaded.some((item) => item.id === linked?.id) ? linked.id : null
	);
	$effect(() => {
		if (visibleTarget !== null)
			document.getElementById(`message-${visibleTarget}`)?.scrollIntoView({ block: 'nearest' });
	});
	$effect(() => {
		const destination = url;
		let current = 0;
		let pending = false;
		let selection = 0;
		async function open(refresh = false) {
			const match = /^#message-(\d+)$/.exec(location.hash);
			if (refresh && (pending || !match || loaded.some((item) => item.id === Number(match[1]))))
				return;
			const version = ++current;
			if (!refresh) {
				selection++;
				linked = null;
				error = '';
			}
			pending = match !== null;
			if (!match) return;
			try {
				const selected = selection;
				const item = await communityRequest<DirectMessage>(destination + '/' + match[1]);
				if (version === current) {
					linked = item;
					applyVote = (poll) => {
						if (selection === selected && linked && !linked.deleted_at)
							linked = { ...linked, poll };
					};
					error = '';
				}
			} catch {
				if (version === current) {
					linked = null;
					error = 'This linked message is unavailable.';
				}
			} finally {
				if (version === current) pending = false;
			}
		}
		const onHashChange = () => void open();
		onHashChange();
		window.addEventListener('hashchange', onHashChange);
		const timer = window.setInterval(() => {
			if (!document.hidden) void open(true);
		}, 9000);
		return () => {
			current++;
			selection++;
			window.clearInterval(timer);
			window.removeEventListener('hashchange', onHashChange);
		};
	});
</script>

{#if linked && !loaded.some((m) => m.id === linked?.id)}<aside aria-label="Linked message">
		<strong>Linked message · {linked.author_name}</strong><MessageBody
			content={linked.deleted_at
				? linked.hidden_at
					? 'Message hidden by staff'
					: 'Message deleted'
				: linked.content}
		/>
		{#if !linked.deleted_at && linked.file_name}<Attachment
				url={url + '/' + linked.id}
				name={linked.file_name}
			/>{/if}
		{#if !linked.deleted_at && linked.poll}<Ballot
				poll={linked.poll}
				url={url + '/' + linked.id + '/vote'}
				onvote={applyVote}
			/>{/if}
	</aside>{:else if error}<p>{error}</p>{/if}
