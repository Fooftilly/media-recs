<script setup>
defineProps({ disabled: Boolean })
const checked = defineModel({ type: Boolean })
</script>
<template>
  <div class="remember">
    <label
      ><input
        type="checkbox"
        v-model="checked"
        :disabled="disabled"
        aria-describedby="remember-risk"
      />Remember this browser for 90 days</label
    >
    <p id="remember-risk">
      Anyone who can use this browser profile can then open your library. Leave this off on a shared
      account.
    </p>
  </div>
</template>
<style scoped>
.remember {
  margin: 16px 0;
}
.login .remember label {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0;
}
input {
  width: auto;
  flex: none;
}
p {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--muted);
}
</style>
