<script setup lang="ts">
// Stored values that are wrong for a split on a closed day (#273, #275); renders nothing without any.
defineProps<{ title: string; effect: string; lines: string[] }>()
</script>

<template>
  <div
    v-if="lines.length"
    class="error split-notice"
    data-testid="split-closed-day"
  >
    <p>{{ title }}</p>
    <ul>
      <li
        v-for="line in lines"
        :key="line"
      >
        {{ line }}
      </li>
    </ul>
    <p>{{ effect }}</p>
  </div>
</template>

<style scoped>
.split-notice {
  overflow-wrap: anywhere;
}
</style>
