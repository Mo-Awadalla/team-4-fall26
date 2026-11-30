import { expect, it } from 'vitest';
import { page } from 'vitest/browser';
import { render } from 'vitest-browser-svelte';
import { FEELINGS } from './feelings';
import VisionFeelings from './VisionFeelings.svelte';

it('keeps a tile and its credit when a Commons picture fails to load', async () => {
	render(VisionFeelings);
	const [artwork] = FEELINGS[0].artworks;
	const label = `${artwork.title}, ${artwork.artist}`;

	const picture = page.getByRole('img', { name: label });
	await expect.element(picture).toBeInTheDocument();
	picture.element().dispatchEvent(new Event('error'));

	await expect.element(picture).toHaveProperty('tagName', 'SPAN');
	await expect
		.element(page.getByRole('link', { name: `${label}, ${artwork.date}` }))
		.toBeInTheDocument();
});
