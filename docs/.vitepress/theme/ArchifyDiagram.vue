<script setup lang="ts">
import { withBase } from "vitepress";

defineProps<{
  name: string;
  alt: string;
  caption?: string;
}>();
</script>

<template>
  <figure class="archify-diagram">
    <img
      class="archify-light"
      :src="withBase(`/diagrams/${name}-light.svg`)"
      :alt="alt"
      loading="lazy"
    />
    <img
      class="archify-dark"
      :src="withBase(`/diagrams/${name}-dark.svg`)"
      :alt="alt"
      loading="lazy"
    />
    <figcaption v-if="caption">{{ caption }}</figcaption>
  </figure>
</template>
