<script setup>
import { onBeforeUnmount, ref } from 'vue'
defineProps({ label: String })
const menu = ref(null)
function close(refocus) {
  menu.value.open = false
  if (refocus) menu.value.querySelector('summary').focus()
}
function outside(event) {
  if (!menu.value.contains(event.target)) close()
}
const stop = () => document.removeEventListener('pointerdown', outside)
function toggled() {
  stop()
  if (menu.value.open) document.addEventListener('pointerdown', outside)
}
// Escape closes only this menu. The page also uses it to clear a selection.
function escape(event) {
  if (!menu.value.open) return
  event.stopPropagation()
  close(true)
}
function left(event) {
  if (event.relatedTarget && !menu.value.contains(event.relatedTarget)) close()
}
onBeforeUnmount(stop)
</script>
<template>
  <details
    ref="menu"
    class="drop-menu"
    @toggle="toggled"
    @keydown.esc="escape"
    @focusout="left"
    @click="$event.target.closest('a') && close()"
  >
    <summary :aria-label="label" :title="label"><slot name="label" /></summary>
    <div class="popover"><slot /></div>
  </details>
</template>
<style scoped>
.drop-menu {
  position: relative;
}
summary {
  display: flex;
  align-items: center;
  gap: 4px;
  list-style: none;
}
summary::-webkit-details-marker {
  display: none;
}
.popover {
  position: absolute;
  z-index: 3;
  right: 0;
  top: calc(100% + 6px);
  width: max-content;
  max-width: min(320px, 84vw);
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: 14px;
  background: var(--paper);
  box-shadow: 0 8px 30px #11131a33;
}
</style>
