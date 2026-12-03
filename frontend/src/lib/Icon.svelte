<script>
  let { name, size = 20 } = $props();
</script>

<svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
  stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
  {#if name === 'download'}
    <path d="M12 3v12m-4-4 4 4 4-4M5 16v4h14v-4" />
  {:else if name === 'shield'}
    <path d="M12 22s7-3 7-9V6l-7-3-7 3v7c0 6 7 9 7 9Z" /><path d="m9 12 2 2 4-4" />
  {:else if name === 'link'}
    <path d="M10 13a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1m2 6a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1" />
  {:else if name === 'headphones'}
    <path d="M4 14v-2a8 8 0 0 1 16 0v2" /><rect x="4" y="13" width="4" height="7" rx="2" />
    <rect x="16" y="13" width="4" height="7" rx="2" />
  {:else if name === 'wave'}
    <path d="M3 10v4m4-7v10m5-13v16m5-13v10m4-7v4" />
  {:else if name === 'video'}
    <rect x="3" y="5" width="18" height="14" rx="3" /><path d="m10 9 5 3-5 3z" />
  {:else if name === 'check'}
    <path d="m5 12 5 5 9-10" />
  {:else if name === 'chevron'}
    <path d="m6 9 6 6 6-6" />
  {:else if name === 'clock'}
    <circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" />
  {:else if name === 'alert'}
    <circle cx="12" cy="12" r="9" /><path d="M12 8v4m0 4h.01" />
  {:else if name === 'close'}
    <path d="m6 6 12 12M18 6 6 18" />
  {/if}
</svg>
