<template>
  <div class="admin-login-wrap">
    <div class="admin-login-card">
      <!--
        ⚠⚠ 2026-12-14（用户）：「我选的腾势图标 刚才发现
          后台登陆页的 login-logo 还是有蓝色背景。」

        原因：这里与之前修过的 side-logo / preview-icon 一模一样，
        漏了三件事：
          ① CSS 无条件 `background: var(--brand-gradient)` → 透明 PNG 被蓝底污染
          ② 模板没有 lightning 分支 → 闪电还是黄色 emoji
          ③ 图片用 object-fit: cover → 裁掉 logo 边角
      -->
      <!--
        ⚠⚠ 2026-12-14（用户）：「在登陆页图标右边加入页面标题的文字」

        原来图标孤零零占一行，下面才是「管理后台」，
        而用户自定义的页面标题被埋在说明段落里。

        现在：图标与页面标题同一行（左图右文），
        下面只保留一句功能说明。
      -->
      <div class="login-brand">
        <span
          v-if="brandIcon.type !== 'none'"
          class="login-logo"
          :class="{ 'is-text': brandIcon.type === 'text' }"
        >
          <img v-if="brandIcon.type === 'image'" :src="brandIcon.value" alt="" />
          <svg
            v-else-if="brandIcon.type === 'lightning'"
            xmlns="http://www.w3.org/2000/svg"
            viewBox="0 0 32 32"
            aria-hidden="true"
          >
            <rect width="32" height="32" rx="8" fill="#1d4ed8" />
            <path d="M18 4 8 18h6l-2 10 12-15h-7z" fill="#fff" />
          </svg>
          <template v-else>{{ brandIcon.value }}</template>
        </span>

        <div class="login-brand-text">
          <!-- 页面标题：用户在「页面品牌设置」里自定义的，默认「BYD车辆能耗与费用面板」 -->
          <h1 class="login-title">{{ auth.config.brand.title || "BYD车辆能耗与费用面板" }}</h1>
          <p class="login-brand-sub">管理后台</p>
        </div>
      </div>

      <p class="login-sub">
        后台包含数据增删改、数据库备份恢复与系统设置，需要管理员密码。
      </p>

      <el-alert
        v-if="auth.notice"
        type="warning"
        :closable="false"
        show-icon
        :title="auth.notice"
        style="margin-bottom: 14px"
      />

      <el-alert
        v-if="!auth.enabled"
        type="warning"
        :closable="false"
        show-icon
        title="后台尚未启用"
        description="数据库与环境变量中都没有管理员密码。请在部署时设置 BYD_ADMIN_PASSWORD 后重启容器。"
        style="margin-bottom: 14px"
      />

      <template v-else>
        <el-input
          ref="passwordRef"
          v-model="password"
          type="password"
          show-password
          size="large"
          placeholder="请输入管理员密码"
          :disabled="submitting"
          @keyup.enter="submit"
        />
        <p v-if="error" class="login-error">{{ error }}</p>
        <el-button
          type="primary"
          size="large"
          style="width: 100%; margin-top: 16px"
          :loading="submitting"
          :disabled="!password"
          @click="submit"
        >
          登录
        </el-button>
      </template>

      <div class="login-foot">
        <a href="/">← 返回前台</a>
        <span>连续 5 次错误将锁定 5 分钟</span>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref } from "vue";
import { auth, login } from "./store";

const password = ref("");
const passwordRef = ref(null);
const error = ref("");
const submitting = ref(false);

const LIGHTNING_CHAR = "⚡";

/**
 * 预设图片前缀（与后端 `brand.PRESET_IMAGE_PREFIX` 保持一致）。
 *
 * ⚠ 2026-12-14（用户）：品牌 LOGO 预设图（BYD / 王朝 / 海洋 / 腾势 / 方程豹 / 仰望）。
 */
const PRESET_IMAGE_PREFIX = "preset:";

/**
 * 登录页品牌图标（与 AdminApp.brandIcon、AdminSettings.previewIcon 完全对齐）。
 *
 * ⚠ 2026-12-14（用户）：之前登录页没跟上修改，
 *   透明 PNG 被蓝底污染，闪电也还是黄色 emoji。
 *
 *   现在三处逻辑完全一致：
 *     none      → 容器不渲染
 *     image     → 透明底显示图片（上传图 或 preset: 预设图）
 *     lightning → 蓝底 + 白闪电 SVG（与 favicon 一致）
 *     text      → 其他 emoji（需蓝底衬托）
 */
const brandIcon = computed(() => {
  const brand = auth.config.brand || {};
  if (brand.icon_kind === "none") return { type: "none" };
  if (brand.icon_kind === "upload" && brand.icon_url) {
    return { type: "image", value: brand.icon_url };
  }
  // ⚠ 2026-12-14：预设图片（icon_kind 仍是 "preset"，但 value 带前缀）
  const val = brand.icon_value || "";
  if (val.startsWith(PRESET_IMAGE_PREFIX) && brand.icon_url) {
    return { type: "image", value: brand.icon_url };
  }
  const fallback = brand.icon_value || LIGHTNING_CHAR;
  if (fallback === LIGHTNING_CHAR) return { type: "lightning" };
  return { type: "text", value: fallback };
});

async function submit() {
  if (!password.value || submitting.value) return;
  submitting.value = true;
  error.value = "";
  try {
    await login(password.value);
    password.value = "";
  } catch (err) {
    error.value = err.message;
  } finally {
    submitting.value = false;
  }
}

onMounted(() => nextTick(() => passwordRef.value?.focus()));
</script>
