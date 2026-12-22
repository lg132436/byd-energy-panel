<template>
  <div>
    <!-- 数据源目录监控 -->
    <div class="panel">
      <div class="panel-head">
        <h3>数据源目录监控</h3>
        <div class="actions-row">
          <el-tag v-if="watch.enabled" type="success" size="small" effect="plain">
            监控中{{ watch.running ? "" : "（线程未运行）" }}
          </el-tag>
          <el-tag v-else type="info" size="small" effect="plain">已关闭</el-tag>
          <el-button size="small" :loading="scanning" @click="scanNow">立即扫描一次</el-button>
          <el-button size="small" :icon="Refresh" @click="loadWatch">刷新状态</el-button>
        </div>
      </div>

      <el-alert type="info" :closable="false" show-icon style="margin-bottom: 14px">
        <template #default>
          三个目录分别对应三种数据，<strong>目录决定业务类型</strong>，系统不做图片分类。
          新图片进目录后会自动识别、校验、入库；识别不了或校验不过的会进
          <strong>「OCR 异常管理」</strong>等人工核对，绝不写错数据。
          系统<strong>只读取</strong>目录里的图片，不复制、不移动、不删除你的原图。
        </template>
      </el-alert>

      <el-form label-width="120px" label-position="left" style="max-width: 980px">
        <el-form-item label="总开关">
          <el-switch v-model="watchForm.enabled" active-text="启用" inactive-text="关闭" />
          <span class="brand-hint" style="margin-left: 12px">
            关闭后后台不再自动扫描（已入库的数据不受影响）
          </span>
        </el-form-item>

        <el-form-item label="扫描间隔">
          <el-input-number
            v-model="watchForm.intervalMinutes"
            :min="watchRange.min"
            :max="watchRange.max"
            :step="1"
            controls-position="right"
            style="width: 140px"
          />
          <span class="brand-hint" style="margin-left: 10px">
            分钟（{{ watchRange.min }}–{{ watchRange.max }} 分钟，即 {{ watchRange.min * 60 }} 秒起）；
            目录变化不频繁，5 分钟足够
          </span>
        </el-form-item>

        <el-form-item label="忽略已存在文件">
          <el-switch v-model="watchForm.skipExisting" active-text="开启" inactive-text="关闭" />
          <span class="brand-hint" style="margin-left: 12px">
            开启后，目录里<strong>接入监控前就已有的图片会被跳过</strong>，只处理之后新进来的。
            <br />
            这样把一个存了几百张历史图的目录接进来时，不会一次性全灌进通知中心。
            需要补录历史时关掉它，或点下方「重新处理已存在文件」。
          </span>
        </el-form-item>
        <el-form-item v-if="watchForm.skipExisting" label=" ">
          <el-button size="small" @click="resetBaseline">重新处理已存在文件</el-button>
          <span class="brand-hint" style="margin-left: 10px">
            清除三个目录的"已存在"记录，下一轮会重新检查全部图片（可能产生大量待处理项）
          </span>
        </el-form-item>
      </el-form>

      <!-- 三个目录 -->
      <div class="watch-list">
        <div v-for="item in watchItems" :key="item.kind" class="watch-card">
          <div class="watch-head">
            <div class="watch-title">
              <!-- ⚠ 2026-12-11（用户）：「引擎标识 样式错误，
                   现在在第二行显示 而且会随窗口宽度变化」
                   根因：`.watch-title` 是 `flex-direction: column`，
                   所以 label 和 tag 必然上下两行。
                   现在把它们包进一个横向的 `.watch-name`。 -->
              <span class="watch-name">
              <span class="watch-label">{{ item.label }}</span>
              <!--
                使用引擎标识（用户 2026-12-11）：
                  「系统设置 watch-label 充电订单 APP月报告 加油机照片
                    右边加一个使用引擎标识。」

                ⚠ 为什么这个标识很重要：
                  充电 / 月报用**通用引擎**（RapidOCR，镜像内自带），
                  加油机照片必须用**增强引擎**（PaddleOCR，需额外下载）。
                  不标出来的话，用户看不出为什么加油目录不工作。

                数据来源：后端 `/api/watch/settings` 的 `requires_engine` 字段
                  · null     → 用通用引擎
                  · "paddle" → 需要 PaddleOCR
              -->
              <el-tag
                v-if="item.requires_engine"
                :type="item.engine_ready ? 'success' : 'warning'"
                size="small"
                effect="plain"
                class="watch-engine-tag"
                :title="item.engine_ready
                  ? '已装 PaddleOCR，加油机照片可自动识别'
                  : '未装 PaddleOCR，该目录不会自动识别（照片会进 OCR 异常管理）'"
              >
                {{ item.engine_ready ? "PaddleOCR" : "需 PaddleOCR（未装）" }}
              </el-tag>
              <el-tag
                v-else
                type="info"
                size="small"
                effect="plain"
                class="watch-engine-tag"
                title="镜像自带 RapidOCR，无需额外安装"
              >
                RapidOCR
              </el-tag>
              </span>
              <span class="watch-desc">{{ item.desc }}</span>
            </div>
            <div class="watch-flags">
              <el-tag v-if="!item.enabled" type="info" size="small" effect="plain">本目录停用</el-tag>
              <el-tag v-else-if="item.ok" type="success" size="small" effect="plain">
                正常 · {{ item.image_count }} 张图片
              </el-tag>
              <!--
                有 host_path = 在容器里（真实部署），目录不可读是真问题 → 红色
                没有 host_path = 本机直接跑（Windows 没有 /proc/mountinfo），
                /photos/xxx 本来就不存在 → 灰色提示，不该用红色吓人
              -->
              <el-tag
                v-else-if="item.configured && item.host_path"
                type="danger"
                size="small"
                effect="plain"
              >
                {{ item.error || "不可用" }}
              </el-tag>
              <el-tag
                v-else-if="item.configured"
                type="info"
                size="small"
                effect="plain"
                title="本机直接运行时，容器内路径不存在属正常现象"
              >
                未在容器内运行（正常）
              </el-tag>
              <el-tag v-else type="info" size="small" effect="plain">未配置</el-tag>
              <!--
                ⚠⚠ 2026-12-11（用户质疑，已修）：
                  用户原话：
                    「⚠ 未安装时「加油机照片」开关不可用 ——
                      避免把注定要人工处理的照片先扫进队列。
                      上面说了 未安装引擎进异常管理人工经过处理按钮入库。
                      这里开关不可用的功能和这条说明不对。」

                  ✅ 用户说得对。原来的矛盾：
                    引擎没装时，扫描**仍在跑**（照片会登记进 OCR 异常管理），
                    但开关却被灰掉、显示为关 → 用户以为没效果，也点不了。

                  现在的口径：
                    · 开关 = 「愿不愿意扫这个目录」，**始终可用**。
                    · 引擎没装时开关照样能开，照片会进异常管理等人工处理。
                    · 「能不能自动入库」由引擎状态决定，用下面的标签说明。
              -->
              <el-switch v-model="item.enabled" size="small" />

              <!-- 引擎就绪性说明（与开关状态无关） -->
              <el-tag
                v-if="item.requires_engine && !item.engine_ready && item.enabled"
                type="warning"
                size="small"
                effect="plain"
                title="会扫描目录，但照片只能进 OCR 异常管理等人工填写（因为没有 PaddleOCR）"
              >
                不自动入库
              </el-tag>
              <el-tag
                v-if="item.requires_engine && item.engine_ready && item.enabled"
                type="success"
                size="small"
                effect="plain"
                title="引擎已就绪，新照片会自动识别并入库"
              >
                自动入库
              </el-tag>
            </div>
          </div>

          <!-- 路径只读展示（用户 2026-11-17：删除修改路径功能，只显示 ENV 变量与当前路径） -->
          <div class="watch-path-readonly">
            <div class="pr-row">
              <span class="pr-key">路径 ENV 变量</span>
              <span class="pr-env">{{ item.env_var }}</span>
            </div>
            <div class="pr-row">
              <span class="pr-key">当前路径</span>
              <span v-if="item.host_path" class="pr-val" :title="item.host_path">
                {{ item.host_path }}
              </span>
              <span v-else class="pr-val pr-unknown">{{ item.path }}</span>
            </div>
          </div>

          <div class="watch-check-row">
            <el-button size="small" :loading="checking[item.kind]" @click="checkOne(item)">
              重新检查
            </el-button>
            <span class="brand-hint" style="margin-left: 8px">
              重新读取该目录，确认挂载与权限没问题
            </span>
          </div>

          <div v-if="checkResult[item.kind]" class="watch-check">
            <span :class="checkResult[item.kind].ok ? 'ok' : 'bad'">
              {{ checkResult[item.kind].ok ? "✓ 可用" : "✗ 不可用" }}
            </span>
            <span v-if="checkResult[item.kind].ok">
              发现 {{ checkResult[item.kind].image_count }} 张图片，{{ checkResult[item.kind].note }}
            </span>
            <span v-else>{{ checkResult[item.kind].error }}</span>
          </div>

          <!-- 加油机照片：可选识别引擎（PaddleOCR）依赖管理 -->
          <div v-if="item.kind === 'fuel'" class="engine-box">
            <div class="engine-head">
              <span class="engine-title">识别引擎</span>
              <!--
                状态判定顺序（用户 2026-11-18：「都导入失败了还显示已启用？」）：
                  1. 真正能加载（installed）→ 绿色"已启用"
                  2. 文件都在但加载失败（files_installed && load_error）→ 红色"无法加载"
                  3. 只有依赖没模型 → 黄色
                  4. 都没有 → 灰色
                之前只看文件是否存在，libgomp 缺失时也显示"已启用"，是错的。
              -->
              <el-tag v-if="engine.installed" type="success" size="small" effect="plain">
                已启用 PaddleOCR
              </el-tag>
              <el-tag
                v-else-if="engine.files_installed"
                type="danger"
                size="small"
                effect="plain"
                :title="engine.load_error"
              >
                依赖已下载，但无法加载
              </el-tag>
              <el-tag v-else-if="engine.deps_installed && !engine.models_present" type="warning" size="small" effect="plain">
                依赖已装，模型缺失
              </el-tag>
              <!--
                ⚠⚠ 2026-12-11（用户质疑，已核实为错误文案）：
                  用户原话：
                    「加油机照片 识别引擎 未安装 · 当前用通用引擎。
                      这里是不是写错了，我记得2.0取消掉了通用引擎,
                      未安装引擎一律进 OCR 异常管理 经过 处理按钮
                      手动添加入库？你确认一下」

                  ✅ 用户记忆正确。代码事实（watch_service.py:1138-1143）：
                      「不能走完整 OCR 流程：RapidOCR 读七段数码管准确率太低
                        （实测金额 2/7、油量 1/7）……
                        所以这里只做「登记 + 通知」，不解析。」

                  所以「当前用通用引擎」是错的 —— 它暗示照片正在被 RapidOCR 识别，
                  实际上**压根不会跑 OCR**，只会逐张登记进「OCR 异常管理」
                  等人工填写。
              -->
              <el-tag v-else type="warning" size="small" effect="plain"
                title="加油机照片是七段数码管，通用引擎读不准，所以不做自动识别；照片会逐张进入 OCR 异常管理，由人工在处理界面填写后入库">
                未安装 · 照片进 OCR 异常管理（不识别）
              </el-tag>
              <span class="engine-spacer" />
              <template v-if="!engine.progress.running">
                <el-button
                  v-if="!engine.installed"
                  size="small"
                  type="primary"
                  :disabled="!platform.supported"
                  @click="startInstall"
                >{{ engine.files_installed ? "重新下载" : "下载依赖" }}</el-button>
                <el-button v-else size="small" @click="uninstallEngine">卸载</el-button>
              </template>
              <el-button
                v-if="engine.installed"
                size="small"
                :loading="retrying"
                @click="retryFuel"
              >重跑待处理照片</el-button>
              <!-- 手动刷新状态：自动轮询漏掉终态时的兜底 -->
              <el-button
                size="small"
                text
                :loading="refreshingEngine"
                title="重新读取引擎状态"
                @click="refreshEngine"
              >刷新状态</el-button>
            </div>

            <!-- 平台自适应：让用户看到"我的机器会装哪个版本" -->
            <div class="engine-platform" :class="platform.supported ? 'ok' : 'bad'">
              <span class="pf-label">运行环境</span>
              <span class="pf-value">{{ platform.label }}</span>
              <span class="pf-sep">·</span>
              <span class="pf-value">Python {{ platform.python }}</span>
              <template v-if="platform.supported && platform.paddle_max_version">
                <span class="pf-sep">·</span>
                <span class="pf-value">
                  将自动下载
                  <b>paddlepaddle {{ platform.paddle_max_version }}</b>
                  的 {{ archLabel }} 版本
                </span>
              </template>
              <span v-if="platform.note" class="pf-note">{{ platform.note }}</span>
            </div>

            <!-- 进度条：只在下载/安装/出错时显示 -->
            <div v-if="engine.progress.phase !== 'idle'" class="engine-progress">
              <!--
                stroke-width 22 + text-inside（用户 2026-11-18：「进度%文字只能显示一半」）：
                  原来 14px 太矮，百分号被裁掉一半。22px 能完整容纳 12px 字号。
              -->
              <el-progress
                :percentage="engine.progress.percent"
                :status="progressStatus"
                :stroke-width="22"
                :text-inside="true"
              />
              <div class="engine-line">
                <span class="engine-msg">{{ engine.progress.message }}</span>
                <span class="engine-bytes">
                  {{ formatBytes(engine.progress.bytes_done) }} /
                  {{ formatBytes(engine.progress.bytes_total) }}
                  <template v-if="engine.progress.bytes_per_second">
                    · {{ formatBytes(engine.progress.bytes_per_second) }}/s
                  </template>
                  <template v-if="engine.progress.elapsed_seconds">
                    · 已用 {{ engine.progress.elapsed_seconds }} 秒
                  </template>
                </span>
              </div>
              <!--
                错误单独一行，但**和 message 相同就不要重复显示**：
                失败时后端把 message 和 error 都设成同一句，
                之前会在界面上连续出现两遍一模一样的文字（实测 2026-11-18）。
              -->
              <div
                v-if="engine.progress.error && engine.progress.error !== engine.progress.message"
                class="engine-error"
              >
                {{ engine.progress.error }}
              </div>
              <el-collapse v-if="engine.progress.log?.length" class="engine-log">
                <el-collapse-item title="下载详情" :name="1">
                  <div v-for="(line, index) in engine.progress.log" :key="index" class="log-line">
                    {{ line }}
                  </div>
                </el-collapse-item>
              </el-collapse>
            </div>

            <!--
              文件都在但加载不起来：单独提示，别让用户以为"装好了能用"。
              最典型的是镜像缺 libgomp.so.1（用户 2026-11-18 实际遇到）。
            -->
            <div
              v-if="!engine.installed && engine.files_installed && engine.load_error"
              class="engine-loadfail"
            >
              <div class="lf-title">依赖已下载完，但引擎无法加载</div>
              <div class="lf-msg">{{ engine.load_error }}</div>
              <div class="lf-hint">
                这类问题通常不是"再下载一次"能解决的 —— 若提示缺少 <code>libgomp.so.1</code>
                等系统库，需要更新 Docker 镜像后重启容器（镜像已内置这些库）。
              </div>
            </div>

            <div class="engine-note">
              <template v-if="engine.installed">
                加油机照片用 <b>PaddleOCR</b> 识别（七段数码管读数 20/21），装好后新照片会自动入库。
                之前「识别不全」转人工的照片，点「重跑待处理照片」可重新识别一次。
              </template>
              <template v-else>
                <!-- ==========================================================
                     ⚠⚠ 2026-12-11（用户第三点）：
                       「注意安装好 PaddleOCR 引擎后 engine-note 的说明要有相应变化。」

                     本块只在 `engine.installed == false` 时渲染（上面的 v-if 已分流），
                     所以它描述的是「**未安装 / 未就绪**」的状态。

                     为什么要再分三种：
                       · 完全没下载       → 提供下载说明
                       · 依赖下载了但模型缺 → 提示补模型，不要重复下载 850MB
                       · 依赖都有但加载失败 → 显示错误原因，不要让人瞎猜
                     ========================================================== -->
                <template v-if="engine.files_installed && engine.load_error">
                  <b>引擎文件已下载，但加载失败</b>。
                  这时照片仍会进入「OCR 异常管理」等人工处理。
                  <br />
                  <span class="engine-size">错误：{{ engine.load_error }}</span>
                  <br />
                  <span class="engine-warn">建议先点「重新下载」覆盖安装；仍失败请看容器日志。</span>
                </template>
                <template v-else-if="engine.deps_installed && !engine.models_present">
                  <b>依赖已安装，模型缺失</b>。
                  点击「下载依赖」补齐模型即可启用。
                  <br />
                  <span class="engine-warn">
                    此时照片仍走人工：新照片会进入「OCR 异常管理」，填写后入库。
                  </span>
                </template>
                <template v-else>
                  <b>照片会全部转人工填写</b>。点击「下载依赖」安装 PaddleOCR，
                  装好并启用后大部分照片可自动入库。
                  <br />
                  <span class="engine-size">
                    下载约 <b>350 MB</b>（64 个依赖包 + 2 个模型），
                    装完实际占用约 <b>850 MB</b>；下载缓存装完会自动清理。
                    下载耗时取决于网络，几分钟到十几分钟。
                    <b>架构与版本由系统自动判断</b>，按当前平台下载对应的安装包。
                  </span>
                  <br />
                  <span class="engine-warn">
                    未安装时「加油机照片」开关仍可开启：
                    扫到的照片会逐张进入「OCR 异常管理」，人工填写后入库。
                  </span>
                </template>
              </template>
            </div>
          </div>

          <!-- 上一轮扫描结果（让用户能看到「刚才那张图怎么没入库」） -->
          <div v-if="lastOutcomeOf(item.kind)?.items?.length" class="watch-last">
            <el-collapse>
              <el-collapse-item :name="item.kind">
                <template #title>
                  <span class="watch-last-title">
                    上一轮：发现 {{ lastOutcomeOf(item.kind).discovered }} 个 ·
                    处理 {{ lastOutcomeOf(item.kind).processed }} ·
                    入库 {{ lastOutcomeOf(item.kind).written }} ·
                    跳过 {{ lastOutcomeOf(item.kind).skipped }} ·
                    失败 {{ lastOutcomeOf(item.kind).failed }}
                  </span>
                </template>
                <div v-for="entry in lastOutcomeOf(item.kind).items" :key="entry.file" class="watch-file">
                  <span class="fname" :title="entry.file">{{ entry.file }}</span>
                  <span class="fstatus" :class="statusClass(entry.status)">{{ statusLabel(entry.status) }}</span>
                  <span class="fmsg">{{ entry.message }}</span>
                </div>
              </el-collapse-item>
            </el-collapse>
          </div>
        </div>
      </div>

      <el-alert
        v-if="watch.duplicate_paths?.length"
        type="warning"
        :closable="false"
        show-icon
        style="margin-top: 12px"
      >
        <template #default>
          有目录被配给了多个业务类型：{{ watch.duplicate_paths.join("、") }}。
          同一张图会被解析两次，请改成一个目录只对应一种数据。
        </template>
      </el-alert>

      <el-alert
        v-if="watch.last_error"
        type="error"
        :closable="false"
        show-icon
        style="margin-top: 12px"
        :title="`后台扫描报错：${watch.last_error}`"
      />

      <div class="watch-actions">
        <el-button type="primary" size="small" :loading="savingWatch" @click="saveWatch">
          保存并立即生效
        </el-button>
        <span class="brand-hint">
          保存后监控线程会按新配置重启，不需要重启容器
        </span>
      </div>
    </div>

    <!-- 后台访问设置 -->
    <div class="panel">
      <div class="panel-head">
        <h3>后台访问设置</h3>
        <el-tag size="small" effect="plain">当前：/{{ pathInfo.admin_path }}</el-tag>
      </div>

      <el-alert type="info" :closable="false" show-icon style="margin-bottom: 14px">
        <template #default>
          后台入口路径可以被改成任意合法路径，改完<strong>立即生效</strong>，旧地址立刻回落到前台。
          路径只允许小写字母、数字和连字符，需小写字母开头，长度 2–32 位，且不能与前台页面或接口冲突。
        </template>
      </el-alert>

      <el-form label-width="120px" label-position="left" style="max-width: 620px">
        <el-form-item label="后台访问路径">
          <el-input v-model="pathForm.adminPath" placeholder="admin" style="width: 260px">
            <template #prepend>/</template>
          </el-input>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" size="small" :loading="savingPath" @click="savePath">保存并切换</el-button>
          <el-button size="small" :loading="resettingPath" @click="resetPath">恢复默认</el-button>
          <a :href="pathInfo.url" target="_blank" rel="noopener" style="margin-left: 8px; font-size: 12.5px">
            在新标签页打开当前入口
          </a>
        </el-form-item>
      </el-form>

      <p class="admin-empty" style="padding: 0; text-align: left">
        已保留路径（不可使用）：{{ reservedText }}
      </p>
    </div>

    <!-- 管理员安全设置 -->
    <div class="panel">
      <div class="panel-head">
        <h3>管理员安全设置</h3>
        <div class="actions-row">
          <el-button size="small" :icon="SwitchButton" @click="signOut">安全退出</el-button>
        </div>
      </div>

      <el-alert type="info" :closable="false" show-icon style="margin-bottom: 14px">
        <template #default>
          密码以 PBKDF2-HMAC-SHA256 加盐哈希保存在数据库里（不是明文），修改后立即生效，
          容器重启或数据库恢复后仍然有效。环境变量 <code>BYD_ADMIN_PASSWORD</code> 只在首次启动时用于初始化。
        </template>
      </el-alert>

      <el-form label-width="120px" label-position="left" style="max-width: 620px">
        <el-form-item label="当前密码">
          <el-input v-model="passwordForm.oldPassword" type="password" show-password autocomplete="current-password" />
        </el-form-item>
        <el-form-item label="新密码">
          <el-input
            v-model="passwordForm.newPassword"
            type="password"
            show-password
            autocomplete="new-password"
            :placeholder="`至少 ${auth.config.min_password_len || 8} 位`"
          />
        </el-form-item>
        <el-form-item label="确认新密码">
          <el-input v-model="passwordForm.confirm" type="password" show-password autocomplete="new-password" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" size="small" :loading="savingPassword" @click="savePassword">修改密码</el-button>
        </el-form-item>
      </el-form>
    </div>

    <!-- 页面品牌设置 -->
    <div class="panel">
      <div class="panel-head">
        <h3>页面品牌设置</h3>
        <span class="na" style="font-size: 12px">影响前台页面标题与图标，不影响统计口径</span>
      </div>

      <!--
        ⚠⚠ 2026-12-14（用户）：
          「品牌设置加 el-alert 位置错了，应该加在 panel-head 下面。
            后台访问设置 管理员安全设置 都是在这个位置。」
          「写上图片保存位置 /data/uploads/logo，上传后会生成压缩版，
            以及删除后 2 个文件全删的说明。」

        ── 为什么放这里──
        与同页的「后台访问设置」「管理员安全设置」保持一致：
          panel-head（标题 + 右侧标签）
          ↓
          el-alert（用法说明，每个面板都有一条）
          ↓
          表单内容

        ⚠ 这条说明不再按 iconKind 切换显示 ——
          它讲的是上传/压缩/删除的整体规则，
          不仅仅适用于「上传图片」模式（删除时不分模式）。
      -->
      <el-alert type="info" :closable="false" show-icon style="margin-bottom: 14px">
        <template #default>
          图片保存位置：<code>/data/uploads/logo</code>。
          上传后会自动生成压缩版：原图 <code>BYD.png</code> → 压缩版
          <code>BYD_m.png</code>（≤ 128px，实际使用的就是它）；
          删除时<strong>原图与压缩版会一起删掉</strong>，不可恢复。
        </template>
      </el-alert>

      <div class="brand-form">
        <div class="brand-row">
          <label>页面标题</label>
          <el-input v-model="brandForm.title" size="small" maxlength="24" show-word-limit style="width: 280px" />
        </div>

        <div class="brand-row">
          <label>图标方式</label>
          <el-radio-group v-model="brandForm.iconKind" size="small">
            <el-radio-button value="preset">预设图标</el-radio-button>
            <el-radio-button value="upload">上传图片</el-radio-button>
            <el-radio-button value="none">不显示</el-radio-button>
          </el-radio-group>
        </div>

        <div v-if="brandForm.iconKind === 'preset'" class="brand-row">
          <label>选择图标</label>
          <div class="preset-list">
            <!--
              ⚠⚠ 2026-12-14（用户）：「闪电 的 预设图标 还是显示成了黄色。」

              原因：这里直接 `{{ item.key }}` 渲染 emoji，
              没有像预览区那样把 `⚡` 换成 SVG。

              现在三处全对齐（侧边栏 / 预览 / 选择器）：
                闪电 `⚡` → SVG 蓝底白闪电（与 favicon 一致）
                其他 emoji → 原样渲染
            -->
            <button
              v-for="item in presets"
              :key="item.key"
              type="button"
              class="preset-btn"
              :class="{ active: brandForm.iconValue === item.key }"
              :title="item.label"
              @click="brandForm.iconValue = item.key"
            >
              <svg
                v-if="item.key === LIGHTNING_CHAR"
                xmlns="http://www.w3.org/2000/svg"
                viewBox="0 0 32 32"
                aria-hidden="true"
              >
                <rect width="32" height="32" rx="8" fill="#1d4ed8" />
                <path d="M18 4 8 18h6l-2 10 12-15h-7z" fill="#fff" />
              </svg>
              <template v-else>{{ item.key }}</template>
            </button>
          </div>
        </div>

        <!--
          ⚠⚠ 2026-12-14（用户）：
            「把 BYD车辆能耗与费用面板2.0\ICO 下面的这些图标添加为
              后台 系统设置 页面品牌设置 预设图标
              海洋.png / 腾势.png / 方程豹.png / BYD.png / 王朝.png / 仰望.png」

          与上面 emoji 预设并列的第二种「预设」：品牌 LOGO 图片。
          值存 `preset:byd`，后端 `brand_presets/` 目录提供文件。
        -->
        <div v-if="brandForm.iconKind === 'preset' && presetImages.length" class="brand-row">
          <label>品牌 LOGO</label>
          <div class="preset-logo-list">
            <button
              v-for="item in presetImages"
              :key="item.key"
              type="button"
              class="preset-logo-btn"
              :class="{ active: brandForm.iconValue === item.value }"
              :title="item.label"
              @click="pickPresetImage(item)"
            >
              <img :src="item.url" :alt="item.label" />
            </button>
          </div>
        </div>

        <div v-if="brandForm.iconKind === 'upload'" class="brand-row">
          <label>上传图片</label>
          <el-upload
            :show-file-list="false"
            accept="image/png,image/jpeg,image/webp"
            :before-upload="onIconUpload"
          >
            <el-button size="small">选择 PNG / JPG / WebP</el-button>
          </el-upload>
          <span class="brand-hint">不超过 512 KB，仅支持 PNG / JPG / WebP</span>
        </div>

        <!--
          ⚠⚠ 2026-12-14（用户）：
            「上传的图标 .../data/uploads/brand-icon-xxx.png，在 NAS 里还有，
              但我切换其他图标再切换回来就看不到了，会造成残留。
              修改在 /data/uploads 下面创建一个 LOGO 文件夹，上传的图标全在这里，
              下次选择图标方式 上传图片 的时候自动显示 LOGO 文件夹已经有的图标。」
        -->
        <div v-if="brandForm.iconKind === 'upload' && uploadedIcons.length" class="brand-row">
          <label>已有图标</label>
          <div class="uploaded-list">
            <span
              v-for="item in uploadedIcons"
              :key="item.name"
              class="uploaded-wrap"
            >
              <button
                type="button"
                class="uploaded-btn"
                :class="{ active: brandForm.iconUrl === item.url }"
                :title="item.label || item.name"
                @click="pickUploadedIcon(item)"
              >
                <img :src="item.url" :alt="item.name" />
              </button>
              <!--
                ⚠ 2026-12-14（用户）：「「已有图标」列表直接点选
                  也没有考虑到删除图标的问题？」

                  ✅ 确实漏了。只能选不能删，列表会越积越多。
                  现在每张图标右上角加一个 ×，点一下删掉那张。
              -->
              <button
                type="button"
                class="uploaded-del"
                title="删除这张图标"
                aria-label="删除图标"
                @click.stop="removeUploadedIcon(item)"
              >
                ×
              </button>
            </span>
          </div>
        </div>

        <div class="brand-row">
          <label>预览</label>
          <div class="brand-preview">
            <!--
              ⚠⚠ 2026-12-14（用户）：
                「上传了透明背景的 PNG，side-logo 显示没问题了，
                  但是页面品牌设置 预览 还是有个蓝底。」
                「预设的 闪电 图标，side-logo 和 favicon 都没问题了，
                  但是页面品牌设置 选择图标和预览 还是黄色闪电。」
                「图标方式 不显示，预览 还有个蓝底。」

              原因：这个预览区用的是**独立的** `previewIcon` 逻辑，
              上一轮只修了 `AdminApp.vue`（侧边栏），预览没跟上。

              现在与 AdminApp 完全对齐：
                none      → 整个图标容器不渲染
                image     → 透明底显示图片
                lightning → 蓝底 + 白闪电 SVG
                text      → 其他 emoji（需蓝底衬托）
            -->
            <span
              v-if="previewIcon.type !== 'none'"
              class="preview-icon"
              :class="{ 'is-text': previewIcon.type === 'text' }"
            >
              <img v-if="previewIcon.type === 'image'" :src="previewIcon.value" alt="" />
              <svg
                v-else-if="previewIcon.type === 'lightning'"
                xmlns="http://www.w3.org/2000/svg"
                viewBox="0 0 32 32"
                aria-hidden="true"
              >
                <rect width="32" height="32" rx="8" fill="#1d4ed8" />
                <path d="M18 4 8 18h6l-2 10 12-15h-7z" fill="#fff" />
              </svg>
              <template v-else>{{ previewIcon.value }}</template>
            </span>
            <span class="preview-title">{{ brandForm.title || "BYD车辆能耗与费用面板" }}</span>
          </div>
        </div>

        <div class="brand-actions">
          <el-button type="primary" size="small" :loading="savingBrand" @click="saveBrand">保存设置</el-button>
          <el-button size="small" @click="resetBrand">恢复默认</el-button>
        </div>
      </div>
    </div>

    <!-- 统计总览底部的口径说明 -->
    <div class="panel">
      <div class="panel-head">
        <h3>统计总览 · 数据口径说明</h3>
        <span class="na" style="font-size: 12px">前台「统计总览」最下方的「数据口径与注意事项」板块</span>
      </div>

      <el-alert type="info" :closable="false" show-icon style="margin-bottom: 14px">
        <template #default>
          正文<strong>一行一条</strong>，前台会渲染成项目符号列表，空行自动忽略。
          可用占位符：<code
            v-for="item in notesForm.placeholders"
            :key="item"
            style="margin-right: 8px"
            v-text="'{' + item + '}'"
          ></code>
          —— 保存后前台刷新即可看到。
        </template>
      </el-alert>

      <el-form label-width="96px" label-position="left" style="max-width: 820px">
        <el-form-item label="板块标题">
          <el-input v-model="notesForm.title" :maxlength="notesForm.titleMaxLen" show-word-limit style="width: 320px" />
        </el-form-item>
        <el-form-item label="副标题">
          <el-input
            v-model="notesForm.subtitle"
            :maxlength="notesForm.subtitleMaxLen"
            show-word-limit
            placeholder="标题右侧的小字，可留空"
            style="width: 320px"
          />
        </el-form-item>
        <el-form-item label="正文">
          <el-input
            v-model="notesForm.body"
            type="textarea"
            :rows="12"
            :maxlength="notesForm.bodyMaxLen"
            show-word-limit
            placeholder="一行一条，例如：哨兵耗电为推算值，不是实测值。"
          />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" size="small" :loading="savingNotes" @click="saveNotes">保存文案</el-button>
          <el-button size="small" :loading="resettingNotes" @click="resetNotes">恢复默认</el-button>
          <a href="/" target="_blank" rel="noopener" style="margin-left: 8px; font-size: 12.5px">在前台查看效果</a>
        </el-form-item>
      </el-form>
    </div>

    <div class="panel update-panel">
      <div class="panel-head">
        <h3>版本与更新</h3>
        <span class="version-badge">v{{ auth.config.version || "2.2" }}</span>
      </div>
      <p class="update-desc">
        当前系统版本 <b>v{{ auth.config.version || "2.2" }}</b>。登录后台后会自动检查 GitHub 仓库的最新正式 Release（结果缓存 6 小时），
        也可以点击「检查更新」立即查询；只提示是否有新版本，不会自动升级容器。
      </p>
      <div class="update-row">
        <el-button type="primary" size="small" :loading="checkingUpdate" @click="checkUpdate">
          检查更新
        </el-button>
        <span v-if="updateResult" class="update-msg" :class="`is-${updateResult.status}`">
          {{ updateResult.message }}
        </span>
      </div>
      <p v-if="updateResult && updateResult.latest_version" class="update-meta">
        当前 v{{ updateResult.current_version }} · 最新 v{{ updateResult.latest_version }}
        <template v-if="updateResult.published_at"> · 发布 {{ String(updateResult.published_at).slice(0, 10) }}</template>
      </p>
      <p v-if="updateResult && updateResult.release_url" class="update-link">
        <a :href="updateResult.release_url" target="_blank" rel="noopener">查看 GitHub Release 页面</a>
      </p>
      <p v-if="updateResult && updateResult.configured === false" class="update-hint">
        未配置更新源：请在部署的 .env 设置 BYD_UPDATE_REPO=owner/repo 后重新部署。
      </p>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { SwitchButton, Refresh } from "@element-plus/icons-vue";

import { adminApi, watchApi } from "@/api";
import { auth, loadConfig, logout, updateState, checkForUpdate } from "../store";

const router = useRouter();

// ---------------------------------------------------------------------------
// 数据源目录监控
// ---------------------------------------------------------------------------
const watch = ref({
  enabled: false,
  running: false,
  interval_minutes: 5,
  last_run_at: null,
  rounds: 0,
  last_error: null,
  last_outcomes: [],
  items: [],
  duplicate_paths: [],
});
const watchForm = reactive({ enabled: false, intervalMinutes: 5, skipExisting: true });
const watchRange = reactive({ min: 1, max: 60 });
const savingWatch = ref(false);
const scanning = ref(false);
const checking = reactive({});
const checkResult = reactive({});

/* ---------------- 可选识别引擎（PaddleOCR） ---------------- */
const engine = ref({
  // installed 表示**真正能加载**（后端会真 import 一次），不是"文件下完了"
  installed: false,
  // files_installed 表示依赖包与模型文件都在，但可能加载失败（如缺 libgomp）
  files_installed: false,
  deps_installed: false,
  models_present: false,
  // 文件都在却加载失败时的真实错误（用来显示红色说明）
  load_error: "",
  progress: { phase: "idle", percent: 0, running: false, message: "", log: [] },
  platform: { supported: true, label: "正在探测…", machine: "", python: "", paddle_max_version: "" },
});
const retrying = ref(false);
const refreshingEngine = ref(false);
/** 轮询连续失败次数（超过阈值停掉，避免卡死） */
let pollErrors = 0;
let engineTimer = null;

/**
 * 当前运行环境的架构（由后端 `detect_platform()` 给，不是前端猜）。
 *
 * 为什么要显示：ARM 群晖/飞牛上 paddlepaddle 最高只到 3.2.2，
 * 用户点下载前就该知道"我这儿装的是哪一档"，而不是装完才发现版本不同。
 */
const platform = computed(() => engine.value.platform || {
  supported: true, label: "未知", machine: "", python: "", paddle_max_version: "",
});

/** 架构的中文短名，用于「下载 XX 版本」那句。 */
const archLabel = computed(() => {
  const machine = (platform.value.machine || "").toLowerCase();
  if (["aarch64", "arm64"].includes(machine)) return "ARM64/aarch64";
  if (["x86_64", "amd64"].includes(machine)) return "x86_64";
  if (machine.startsWith("armv")) return "ARM32";
  return machine || "当前平台";
});

const progressStatus = computed(() => {
  const phase = engine.value.progress?.phase;
  if (phase === "error") return "exception";
  if (phase === "done") return "success";
  return undefined;
});

/** 字节数转人类可读（350 MB 这种量级要看得懂）。 */
function formatBytes(value) {
  if (!value) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  let size = value;
  let index = 0;
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024;
    index += 1;
  }
  return `${size.toFixed(index === 0 ? 0 : 1)} ${units[index]}`;
}

async function loadEngine() {
  try {
    const next = await watchApi.engine();
    const wasRunning = Boolean(engine.value?.progress?.running);
    engine.value = next;
    const stillRunning = Boolean(next.progress?.running);

    // 装完了（running: true → false）：停轮询 + **再取一次终态**
    //
    // 用户 2026-11-18：「安装完成但 el-tag / el-switch 没自动更新，
    //                   要刷新网页才显示 已启用 PaddleOCR」
    //
    // 两个原因，都已修：
    //   1. 停轮询那一次拿到的可能是"刚好完成"的中间快照，installed 还没算好
    //      → 停轮询后再拉一次，确保是终态
    //   2. 原来只有 `!stillRunning && engineTimer` 才刷新目录状态；
    //      若那次请求失败（被 catch 吞掉），轮询就再也不会停 → 状态永远不更新
    //      → 加失败计数兜底（见下面 catch）
    if (!stillRunning && engineTimer) {
      clearInterval(engineTimer);
      engineTimer = null;
      try {
        engine.value = await watchApi.engine();
      } catch (error) {
        console.warn("装完后刷新引擎状态失败：", error.message);
      }
      await loadWatch();
      if (wasRunning && engine.value.installed) {
        // 装好了就顺手把「加油机照片」启用 —— 用户点下载的意图就是要用它，
        // 还让他再手动拨一次开关是多余的。
        //
        // ⚠ 必须把**当前所有开关状态**一起提交：只传 items[fuel] 的话，
        //   后端其它字段是 None 不受影响，但用户界面上未保存的改动
        //   会与数据库不一致（下次刷新就回退了）。所以整份 items 都带上。
        try {
          const items = watchItems.value.map((it) => ({
            kind: it.kind,
            enabled: it.kind === "fuel" ? true : Boolean(it.enabled),
          }));
          await watchApi.save({
            enabled: watchForm.enabled,
            skip_existing: watchForm.skipExisting,
            interval_minutes: watchForm.intervalMinutes,
            items,
          });
          await loadWatch();
          ElMessage.success("已启用 PaddleOCR，加油机照片监控已打开");
        } catch (error) {
          // 自动启用失败不算致命：引擎已装好，用户手动拨开关即可
          ElMessage.success("已启用 PaddleOCR");
          console.warn("自动启用加油机照片失败：", error.message);
        }
      }
    }
    pollErrors = 0;
  } catch (error) {
    // 状态读不到不该打断整个页面，但**不能让轮询卡死**
    console.warn("读取引擎状态失败：", error.message);
    pollErrors += 1;
    // 连续失败 5 次（约 10 秒）就停掉轮询，避免无限重试；
    // 用户可点「刷新状态」手动恢复。
    if (engineTimer && pollErrors >= 5) {
      clearInterval(engineTimer);
      engineTimer = null;
      ElMessage.warning("引擎状态刷新失败，请点「刷新状态」重试");
    }
  }
}

async function startInstall() {
  // 平台不支持时按钮本来就 disabled，这里再兜一层（防止旧缓存页面）
  if (!platform.value.supported) {
    ElMessage.error(
      `当前平台（${platform.value.label}）无法安装 PaddleOCR：${platform.value.note || "平台不受支持"}`,
    );
    return;
  }
  try {
    const result = await watchApi.installEngine();
    ElMessage.success(result.message || "已开始下载依赖");
    // 只覆盖 progress，其它字段保持原样
    engine.value = { ...engine.value, progress: result };
    // 下载几分钟，每 2 秒刷一次进度
    if (!engineTimer) engineTimer = setInterval(loadEngine, 2000);
    await loadEngine();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

/**
 * 手动刷新引擎状态。
 *
 * 为什么专门做一个按钮（用户 2026-11-18：「装完了但标签和开关没自动更新」）：
 *   自动轮询在后台装完后会停，但可能因为时序/网络抖动错过终态那一次。
 *   给用户一个「我现在就要看到正确状态」的入口，比让他刷新整个网页好。
 */
async function refreshEngine() {
  refreshingEngine.value = true;
  try {
    engine.value = await watchApi.engine();
    await loadWatch();
    ElMessage.success(
      engine.value.installed ? "已启用 PaddleOCR" : "引擎状态已刷新",
    );
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    refreshingEngine.value = false;
  }
}

async function uninstallEngine() {
  try {
    await ElMessageBox.confirm(
      // ⚠ 2026-12-11：原文案「退回通用引擎」会让人以为卸载后 RapidOCR 会接管 ——
      //   实际上加油燃油照片**根本不跑 OCR**，只会逐张进入 OCR 异常管理。
      "将删除已下载的 PaddleOCR 依赖与模型（占用约 850 MB）。\n\n" +
        "之后加油机照片**不做自动识别**：新照片会逐张进入「OCR 异常管理」，" +
        "在处理界面看图填写后确认入库。\n\n业务数据不受影响。",
      "卸载识别引擎",
      { type: "warning", confirmButtonText: "卸载", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  try {
    engine.value = await watchApi.uninstallEngine();
    ElMessage.success("已卸载");
    await loadWatch();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function retryFuel() {
  retrying.value = true;
  try {
    const result = await watchApi.retryPending("fuel");
    ElMessage.success(result.message || "已重跑");
    await loadWatch();
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    retrying.value = false;
  }
}

/**
 * 页面里的三张卡片。
 *
 * 用「配置」做骨架、用「状态」补体检结果：
 * 状态接口里本来就是按三个 kind 返回的，两者一合并就能同时显示
 * 「用户填的路径」和「这个路径现在到底能不能读」。
 */
const watchItems = computed(() => watch.value.items || []);

async function loadWatch() {
  try {
    const [settings, status] = await Promise.all([watchApi.settings(), watchApi.status()]);
    watchRange.min = settings.interval_range?.min ?? 1;
    watchRange.max = settings.interval_range?.max ?? 60;
    watchForm.enabled = Boolean(status.enabled);
    watchForm.intervalMinutes = status.interval_minutes ?? settings.interval_minutes ?? 5;
    watchForm.skipExisting = settings.skip_existing !== false;

    // 以状态接口的 items 为准（它带 ok / error / image_count），
    // 路径与启用状态同样以数据库为权威。
    watch.value = {
      ...status,
      items: (settings.items || []).map((item) => {
        const live = (status.items || []).find((s) => s.kind === item.kind) || {};
        return { ...item, ...live, path: live.path ?? item.path };
      }),
      notes: settings.notes || [],
    };
  } catch (error) {
    ElMessage.error(error.message);
  }
}

function lastOutcomeOf(kind) {
  return (watch.value.last_outcomes || []).find((o) => o.kind === kind);
}

const STATUS_LABELS = {
  written: "已入库",
  already_done: "已入库（先前）",
  duplicate: "对应已有记录",
  skipped: "跳过",
  waiting_review: "等人工处理",
  rejected_fields: "识别不全，转人工",
  rejected_time: "缺时间，转人工",
  needs_review: "疑似重复，转人工",
  rejected_parse: "无 OCR 结果",
  unreadable: "文件不可读",
  error: "失败",
  ocr_done: "已识别（未入库）",
  ocr_failed: "识别失败",
  pending_ocr: "待识别",
  ingested: "已入库",
};

function statusLabel(status) {
  return STATUS_LABELS[status] || status || "—";
}

function statusClass(status) {
  if (["written", "already_done", "duplicate", "ingested", "ocr_done"].includes(status)) return "ok";
  if (["skipped", "waiting_review"].includes(status)) return "muted";
  if (["rejected_fields", "rejected_time", "needs_review"].includes(status)) return "warn";
  return "bad";
}

function dateTimeText(value) {
  if (!value) return "—";
  return String(value).replace("T", " ").slice(0, 19);
}

/** 重新检查某个目录（路径不可改，只刷新挂载与权限状态）。 */
async function checkOne(item) {
  checking[item.kind] = true;
  try {
    const result = await watchApi.check(item.kind);
    // 接口返回 {items:[...], ok}；取本类型那一条
    const found = (result.items || []).find((x) => x.kind === item.kind) || {};
    checkResult[item.kind] = found;
    if (found.ok) {
      ElMessage.success(`${item.label}：目录可用（${found.image_count} 张图片）`);
    } else {
      ElMessage.warning(`${item.label}：${found.error || "不可用"}`);
    }
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    checking[item.kind] = false;
  }
}

async function saveWatch() {
  savingWatch.value = true;
  try {
    await watchApi.save({
      enabled: watchForm.enabled,
      skip_existing: watchForm.skipExisting,
      interval_minutes: watchForm.intervalMinutes,
      // 路径不可改，只提交启用状态
      items: watchItems.value.map((item) => ({
        kind: item.kind,
        // 引擎没装时加油机照片不允许启用（后端也会拒绝，这里只是提前对齐）
        enabled: item.kind === "fuel" && !engine.value.installed ? false : Boolean(item.enabled),
      })),
    });
    await loadWatch();
    ElMessage.success("目录监控设置已保存，监控线程已按新配置重启");
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    savingWatch.value = false;
  }
}

/** 清除「已存在」记录，让目录里的旧图重新纳入处理。 */
async function resetBaseline() {
  try {
    await ElMessageBox.confirm(
      "将清除三个目录的「已存在」记录，下一轮扫描会把目录里的所有图片重新检查一遍。\n\n" +
        "如果目录里有几百张历史图，可能产生大量待处理项和「疑似重复」通知。确认继续？",
      "重新处理已存在文件",
      { type: "warning", confirmButtonText: "确认清除", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  try {
    const result = await watchApi.resetBaseline();
    ElMessage.success(result.message || "已清除");
    await loadWatch();
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function scanNow() {
  if (!watchForm.enabled) {
    ElMessage.warning("请先开启总开关并保存");
    return;
  }
  scanning.value = true;
  try {
    const result = await watchApi.scan();
    await loadWatch();
    ElMessage.success(
      `扫描完成：发现 ${result.discovered} 个文件，处理 ${result.processed} 个，` +
        `入库 ${result.written} 个，转人工/跳过 ${result.skipped + result.failed} 个`,
    );
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    scanning.value = false;
  }
}

/* 目录浏览功能已删除（用户 2026-11-17：路径不可改，挑路径没有意义） */

const pathInfo = ref({ admin_path: auth.config.admin_path, url: auth.config.url });
const pathForm = reactive({ adminPath: auth.config.admin_path });
const savingPath = ref(false);
const resettingPath = ref(false);

const passwordForm = reactive({ oldPassword: "", newPassword: "", confirm: "" });
const savingPassword = ref(false);

const presets = ref([]);
/** 品牌 LOGO 预设图（2026-12-14 用户要求：BYD / 王朝 / 海洋 / 腾势 / 方程豹 / 仰望） */
const presetImages = ref([]);
const brandForm = reactive({ title: "", iconKind: "preset", iconValue: "⚡", iconUrl: null });
/** LOGO/ 里已上传的图标（2026-12-14 用户要求列出供直接选） */
const uploadedIcons = ref([]);

/** 选一张已上传的图标（不重复上传） */
function pickUploadedIcon(item) {
  brandForm.iconKind = "upload";
  brandForm.iconUrl = item.url;
  // ⚠⚠ 2026-12-14（用户）：「切换已有图标功能失效。
  //   选中一个 点保存设置 不生效」
  //
  //   根因有两个：
  //     ① saveBrand 的 payload 里**没有 upload 分支** → icon_kind 没传
  //     ② 这里只设了 iconUrl，没设 iconValue → 后端不知道要存哪个文件名
  //
  //   现在同时设 iconValue（= 文件名），与后端的 KEY_ICON_VALUE 对齐。
  brandForm.iconValue = item.name;
}

/**
 * 删除 LOGO/ 里的一张图标（2026-12-14 用户要求）。
 *
 * ⚠ 如果删的是当前正在用的那张，后端会自动回退到预设闪电，
 *   这里同步把表单状态也改回去，避免界面显示破图。
 */
async function removeUploadedIcon(item) {
  try {
    await ElMessageBox.confirm(
      `确定删除「${item.label || item.name}」吗？\n\n` +
        "会同时删除原图与压缩版，不可恢复。",
      "删除图标",
      {
        type: "warning",
        confirmButtonText: "确定删除",
        cancelButtonText: "取消",
      },
    );
  } catch {
    return; // 用户取消
  }

  try {
    const result = await adminApi.deleteIcon(item.name);
    uploadedIcons.value = result.uploaded_icons || [];

    // 删的是当前图标 → 表单同步回退
    if (result.was_active) {
      brandForm.iconKind = result.icon_kind;
      brandForm.iconValue = result.icon_value;
      brandForm.iconUrl = result.icon_url || null;
    }
    ElMessage.success("已删除图标");
  } catch (error) {
    ElMessage.error(error.message || "删除失败");
  }
}
const savingBrand = ref(false);

/** 统计总览口径说明 */
const notesForm = reactive({
  title: "",
  subtitle: "",
  body: "",
  placeholders: [],
  titleMaxLen: 40,
  subtitleMaxLen: 60,
  bodyMaxLen: 6000,
});
const savingNotes = ref(false);
const resettingNotes = ref(false);
const checkingUpdate = computed(() => updateState.checking);
const updateResult = computed(() => updateState.result);

async function checkUpdate() {
  try {
    await checkForUpdate({ force: true });
  } catch (error) {
    ElMessage.error(error.message || "检查更新失败");
  }
}

const reservedText = computed(() => (auth.config.reserved_paths || []).join("、") || "—");

/**
 * 预览图标（与 AdminApp.brandIcon 完全对齐）。
 *
 * ⚠⚠ 2026-12-14（用户）：预览区与侧边栏不一致（预览蓝底 / 黄色闪电）。
 *
 * 原因：上一轮只修了 `AdminApp.vue` 的 `brandIcon`，
 *   这里的 `previewIcon` 是**另一份独立实现**，没跟上。
 *
 * 现在两处逻辑完全一致：
 *   · 闪电 `⚡` → `type: "lightning"`（SVG 蓝底白闪电）
 *   · 其他 emoji → `type: "text"`（需蓝底衬托）
 *   · 上传图片 → `type: "image"`（透明底）
 *   · 不显示 → `type: "none"`（容器不渲染）
 */
const LIGHTNING_CHAR = "⚡";

/**
 * 预设图片前缀（与后端 `brand.PRESET_IMAGE_PREFIX` 保持一致）。
 *
 * ⚠ 2026-12-14（用户）：品牌 LOGO 预设图。
 */
const PRESET_IMAGE_PREFIX = "preset:";

const previewIcon = computed(() => {
  if (brandForm.iconKind === "none") return { type: "none", value: "" };
  if (brandForm.iconKind === "upload" && brandForm.iconUrl) {
    return { type: "image", value: brandForm.iconUrl };
  }
  // ⚠ 2026-12-14：预设图片（BYD / 王朝 / …）
  const raw = brandForm.iconValue || "";
  if (raw.startsWith(PRESET_IMAGE_PREFIX) && brandForm.iconUrl) {
    return { type: "image", value: brandForm.iconUrl };
  }
  // 上传模式但还没选图：回退到闪电预览
  if (brandForm.iconKind === "upload") return { type: "lightning" };
  const val = raw || LIGHTNING_CHAR;
  if (val === LIGHTNING_CHAR) return { type: "lightning" };
  return { type: "text", value: val };
});

/**
 * 选一张预设图片（2026-12-14 用户要求）。
 *
 * ⚠ 与 `pickUploadedIcon` 的区别：
 *   预设图不是上传文件，值用 `preset:xxx`，并把 `iconUrl` 设成后端给的 URL，
 *   这样预览区能立刻显示，不必等保存后重新拉接口。
 */
function pickPresetImage(item) {
  brandForm.iconKind = "preset";
  brandForm.iconValue = item.value;
  brandForm.iconUrl = item.url;
}

async function loadPath() {
  try {
    pathInfo.value = await adminApi.path();
    pathForm.adminPath = pathInfo.value.admin_path;
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function loadBrand() {
  try {
    const data = await adminApi.brand();
    presets.value = data.presets || [];
    presetImages.value = data.preset_images || [];
    brandForm.title = data.title;
    brandForm.iconKind = data.icon_kind;
    brandForm.iconValue = data.icon_kind === "upload" ? "" : data.icon_value;
    brandForm.iconUrl = data.icon_url || null;
  // ⚠ 2026-12-14：列出 LOGO/ 里已有的图标
  uploadedIcons.value = data.uploaded_icons || [];
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function savePath() {
  const next = (pathForm.adminPath || "").trim().replace(/^\/+|\/+$/g, "");
  if (!next) {
    ElMessage.warning("请输入后台访问路径");
    return;
  }
  if (next === pathInfo.value.admin_path) {
    ElMessage.info("路径没有变化");
    return;
  }
  savingPath.value = true;
  try {
    const result = await adminApi.updatePath(next);
    pathInfo.value = { ...pathInfo.value, ...result };
    pathForm.adminPath = result.admin_path;
    await loadConfig();
    ElMessage.success(`后台路径已改为 /${result.admin_path}，旧地址已失效`);
    await ElMessageBox.alert(
      `新入口：/${result.admin_path}\n页面即将跳到新地址，请更新收藏夹。`,
      "路径已修改",
      { confirmButtonText: "立即前往" },
    );
    window.location.href = `/${result.admin_path}/settings`;
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    savingPath.value = false;
  }
}

async function resetPath() {
  resettingPath.value = true;
  try {
    const result = await adminApi.resetPath();
    pathInfo.value = { ...pathInfo.value, ...result };
    pathForm.adminPath = result.admin_path;
    await loadConfig();
    ElMessage.success(`已恢复默认路径 /${result.admin_path}`);
    window.location.href = `/${result.admin_path}/settings`;
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    resettingPath.value = false;
  }
}

async function savePassword() {
  const min = auth.config.min_password_len || 8;
  if (!passwordForm.oldPassword) {
    ElMessage.warning("请输入当前密码");
    return;
  }
  if ((passwordForm.newPassword || "").length < min) {
    ElMessage.warning(`新密码至少 ${min} 位`);
    return;
  }
  if (passwordForm.newPassword !== passwordForm.confirm) {
    ElMessage.warning("两次输入的新密码不一致");
    return;
  }
  savingPassword.value = true;
  try {
    const result = await adminApi.changePassword(passwordForm.oldPassword, passwordForm.newPassword);
    ElMessage.success(result.message || "密码已更新，请重新登录");
    passwordForm.oldPassword = "";
    passwordForm.newPassword = "";
    passwordForm.confirm = "";
    // 服务端已作废所有令牌，这里同步回到登录页
    await logout();
    router.replace("/");
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    savingPassword.value = false;
  }
}

async function saveBrand() {
  savingBrand.value = true;
  try {
    const payload = { title: brandForm.title };
    if (brandForm.iconKind === "preset") {
      payload.icon_kind = "preset";
      payload.icon_value = brandForm.iconValue || "⚡";
    } else if (brandForm.iconKind === "none") {
      payload.icon_kind = "none";
    } else if (brandForm.iconKind === "upload") {
      // ⚠⚠ 2026-12-14（用户）：原来**漏了这个分支**，
      //   选中已有图标后点保存，icon_kind 根本没传 → 不生效。
      payload.icon_kind = "upload";
      // iconValue 存的是**文件名**（后端用它定位图片）
      if (brandForm.iconValue) {
        payload.icon_value = brandForm.iconValue;
      }
    }
    const result = await adminApi.updateBrand(payload);
    brandForm.iconKind = result.icon_kind;
    brandForm.iconValue = result.icon_value;
    brandForm.iconUrl = result.icon_url || null;
    uploadedIcons.value = result.uploaded_icons || [];
    await loadConfig();
    ElMessage.success("页面品牌已保存，前台刷新后生效");
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    savingBrand.value = false;
  }
}

async function resetBrand() {
  try {
    const result = await adminApi.resetIcon();
    presets.value = result.presets || [];
    presetImages.value = result.preset_images || [];
    brandForm.title = result.title;
    brandForm.iconKind = result.icon_kind;
    brandForm.iconValue = result.icon_value;
    // ⚠ 2026-12-14：用后端返回的 icon_url（预设图片时非空），不要写死 null，
    //   否则重置后若默认值将来变成图片，预览区会拿不到 URL。
    brandForm.iconUrl = result.icon_url || null;
    await loadConfig();
    ElMessage.success("已恢复默认标题与图标");
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function onIconUpload(file) {
  try {
    const result = await adminApi.uploadIcon(file);
    brandForm.iconKind = "upload";
    // ⚠ 2026-12-14：同步 iconValue（= 真实文件名）。
    //   不同步的话，之前选过预设图（`preset:byd`）会残留，
    //   再点保存时后端会同时收到 kind=upload + value=preset:byd。
    brandForm.iconValue = result.icon_value || "";
    brandForm.iconUrl = result.icon_url || null;
    uploadedIcons.value = result.uploaded_icons || [];
    await loadConfig();
    ElMessage.success("图标已上传");
  } catch (error) {
    ElMessage.error(error.message);
  }
  return false;
}

async function signOut() {
  await logout();
  ElMessage.success("已安全退出");
  router.replace("/");
}

function applyNotes(data) {
  notesForm.title = data.title || "";
  notesForm.subtitle = data.subtitle || "";
  notesForm.body = data.body || "";
  notesForm.placeholders = data.placeholders || [];
  notesForm.titleMaxLen = data.title_max_len || 40;
  notesForm.subtitleMaxLen = data.subtitle_max_len || 60;
  notesForm.bodyMaxLen = data.body_max_len || 6000;
}

async function loadNotes() {
  try {
    applyNotes(await adminApi.notes());
  } catch (error) {
    ElMessage.error(error.message);
  }
}

async function saveNotes() {
  if (!notesForm.title.trim()) {
    ElMessage.warning("板块标题不能为空");
    return;
  }
  savingNotes.value = true;
  try {
    applyNotes(
      await adminApi.updateNotes({
        title: notesForm.title,
        subtitle: notesForm.subtitle,
        body: notesForm.body,
      }),
    );
    ElMessage.success("口径说明已保存，前台刷新后生效");
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    savingNotes.value = false;
  }
}

async function resetNotes() {
  resettingNotes.value = true;
  try {
    applyNotes(await adminApi.resetNotes());
    ElMessage.success("已恢复默认文案");
  } catch (error) {
    ElMessage.error(error.message);
  } finally {
    resettingNotes.value = false;
  }
}

onMounted(async () => {
  await Promise.all([loadPath(), loadBrand(), loadNotes(), loadWatch(), loadEngine()]);
  // 共享自动检测：进入设置页时也确保检查一次（6 小时缓存内不会重复请求）。
  checkForUpdate().catch(() => {});
  // 进页面时如果正在下载，直接接着看进度
  if (engine.value.progress?.running && !engineTimer) {
    engineTimer = setInterval(loadEngine, 2000);
  }
});

onBeforeUnmount(() => {
  if (engineTimer) {
    clearInterval(engineTimer);
    engineTimer = null;
  }
});
</script>

<style scoped>
.brand-form {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

/* ---------- 数据源目录监控 ---------- */
.watch-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 4px;
}

.watch-card {
  border: 1px solid var(--line);
  border-radius: 9px;
  background: var(--card2);
  padding: 11px 13px;
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.watch-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
}

.watch-title {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 200px;
  flex: 1;
}

/* 目录名 + 引擎标识：横向一行（用户 2026-12-11）
   ⚠ `flex-wrap: nowrap` 锁死：不允许标识被挤到第二行，
     也不允许随窗口宽度变化而换行。
     窄屏时让标识自身缩小（`flex-shrink`），而不是换行。 */
.watch-name {
  display: flex;
  align-items: center;
  gap: 0;
  flex-wrap: nowrap;
  min-width: 0;
}

.watch-label {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text);
}

/* 使用引擎标识（用户 2026-12-11）：紧跟在目录名后面。
   ⚠ 加 `flex: 0 0 auto` 防止被 .watch-title 的弹性布局挤扁；
     加 `white-space: nowrap` 防止「需 PaddleOCR（未装）」被折成两行。 */
.watch-engine-tag {
  /* ⚠ 2026-12-11（用户）：原来 `flex: 0 0 auto` 会让标识始终占满原宽度，
     窄窗口时目录名被挤到下一行。
     改成允许收缩（`flex-shrink: 1`）+ 不换行，文字展开自己的长度。 */
  flex: 0 1 auto;
  min-width: 0;
  white-space: nowrap;
  margin-left: 8px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.watch-desc {
  font-size: 11.5px;
  color: var(--dim);
}

.watch-flags {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.watch-check {
  font-size: 11.5px;
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  color: var(--sub);
}

.watch-check .ok {
  color: #34d399;
  font-weight: 600;
}

.watch-check .bad {
  color: #f87171;
  font-weight: 600;
}

/* ---------- 路径只读展示（路径不可改，只显示 ENV 与当前值） ---------- */
.watch-path-readonly {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 9px 11px;
  border-radius: 7px;
  background: rgba(56, 189, 248, 0.05);
  border: 1px solid rgba(56, 189, 248, 0.16);
}

.watch-path-readonly .pr-row {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 12px;
  line-height: 1.6;
}

.watch-path-readonly .pr-key {
  flex: 0 0 96px;
  color: var(--dim);
  font-size: 11.5px;
}

.watch-path-readonly .pr-env {
  font-family: Consolas, Monaco, monospace;
  font-size: 12px;
  color: #fbbf24;
  background: rgba(251, 191, 36, 0.1);
  padding: 1px 7px;
  border-radius: 4px;
}

.watch-path-readonly .pr-val {
  font-family: Consolas, Monaco, monospace;
  font-size: 12px;
  color: var(--text);
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.watch-path-readonly .pr-unknown {
  color: #fbbf24;
  font-family: inherit;
}

.watch-check-row {
  display: flex;
  align-items: center;
}

/* 宿主 ⇄ 容器 映射提示 */
.watch-last-title {
  font-size: 11.5px;
  color: var(--dim);
}

.watch-file {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: 11.5px;
  padding: 3px 0;
  border-bottom: 1px dashed var(--line);
  line-height: 1.5;
}

.watch-file:last-child {
  border-bottom: none;
}

.watch-file .fname {
  flex: 0 0 auto;
  max-width: 260px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text);
  font-family: Consolas, Monaco, monospace;
}

.watch-file .fstatus {
  flex: 0 0 auto;
  font-weight: 600;
}

.watch-file .fstatus.ok {
  color: #34d399;
}

.watch-file .fstatus.warn {
  color: #fbbf24;
}

.watch-file .fstatus.bad {
  color: #f87171;
}

.watch-file .fstatus.muted {
  color: var(--dim);
}

.watch-file .fmsg {
  flex: 1;
  min-width: 0;
  color: var(--dim);
  word-break: break-all;
}

.watch-actions {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 14px;
}

/* ---------- 加油机照片：可选识别引擎 ---------- */
.engine-box {
  border: 1px dashed var(--line);
  border-radius: 8px;
  padding: 9px 11px;
  background: rgba(255, 255, 255, 0.015);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.engine-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.engine-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--text);
}

.engine-spacer {
  flex: 1;
}

.engine-progress {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.engine-line {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 11.5px;
  color: var(--sub);
}

.engine-msg {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.engine-bytes {
  color: var(--dim);
  font-variant-numeric: tabular-nums;
  flex: 0 0 auto;
}

.engine-error {
  font-size: 11.5px;
  color: #f87171;
  line-height: 1.6;
  word-break: break-all;
}

/* 依赖已下载但引擎加载失败（比如镜像缺 libgomp.so.1） */
.engine-loadfail {
  margin-top: 8px;
  padding: 10px 12px;
  border-radius: 7px;
  background: rgba(248, 113, 113, 0.08);
  border: 1px solid rgba(248, 113, 113, 0.28);
  line-height: 1.65;
}

.engine-loadfail .lf-title {
  font-size: 12.5px;
  font-weight: 600;
  color: #fca5a5;
  margin-bottom: 5px;
}

.engine-loadfail .lf-msg {
  font-family: Consolas, Monaco, monospace;
  font-size: 11px;
  color: #f87171;
  word-break: break-all;
  max-height: 120px;
  overflow-y: auto;
  padding: 6px 8px;
  border-radius: 5px;
  background: rgba(0, 0, 0, 0.25);
  white-space: pre-wrap;
}

.engine-loadfail .lf-hint {
  font-size: 11px;
  color: var(--dim);
  margin-top: 7px;
}

.engine-loadfail .lf-hint code {
  font-family: Consolas, Monaco, monospace;
  background: rgba(255, 255, 255, 0.08);
  padding: 0 4px;
  border-radius: 3px;
  color: var(--sub);
}

/* 进度条加高后，让条内文字垂直居中且不裁切（用户 2026-11-18 反馈） */
.engine-progress :deep(.el-progress-bar__innerText) {
  font-size: 11.5px;
  line-height: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
  padding-bottom: 0;
}

.engine-log :deep(.el-collapse-item__header) {
  font-size: 11.5px;
  height: 28px;
  line-height: 28px;
  color: var(--dim);
}

.engine-log :deep(.el-collapse-item__wrap) {
  border-bottom: none;
}

.log-line {
  font-family: Consolas, Monaco, monospace;
  font-size: 10.5px;
  line-height: 1.7;
  color: var(--dim);
  white-space: pre-wrap;
  word-break: break-all;
}

.engine-note {
  font-size: 11.5px;
  line-height: 1.75;
  color: var(--sub);
}

.engine-note b {
  color: var(--accent);
}

.engine-warn {
  color: #fbbf24;
}

.engine-size {
  color: var(--sub);
}

/* ---------- 平台信息（架构自动判断） ---------- */
.engine-platform {
  display: flex;
  align-items: baseline;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 11.5px;
  padding: 6px 9px;
  border-radius: 6px;
  line-height: 1.7;
}

.engine-platform.ok {
  background: rgba(52, 211, 153, 0.07);
  border: 1px solid rgba(52, 211, 153, 0.25);
}

.engine-platform.bad {
  background: rgba(248, 113, 113, 0.08);
  border: 1px solid rgba(248, 113, 113, 0.3);
}

.engine-platform .pf-label {
  font-weight: 600;
  color: var(--dim);
}

.engine-platform .pf-value {
  color: var(--text);
}

.engine-platform .pf-value b {
  color: var(--accent);
}

.engine-platform .pf-sep {
  color: var(--line);
}

.engine-platform .pf-note {
  width: 100%;
  color: #fbbf24;
}

.engine-platform.bad .pf-value {
  color: #fca5a5;
}

/* ---------- 目录浏览 ---------- */
.brand-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.brand-row > label {
  width: 80px;
  flex: 0 0 auto;
  font-size: 13px;
  color: var(--sub);
}

.preset-list {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.preset-btn {
  width: 40px;
  height: 40px;
  border-radius: 9px;
  border: 1px solid var(--line);
  background: var(--card2);
  color: #fff;
  font-size: 20px;
  line-height: 1;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.preset-btn.active {
  border-color: var(--accent);
  box-shadow: 0 0 0 2px var(--accent) inset;
}

/* ---------------------------------------------------------------------------
 * 品牌 LOGO 预设图（2026-12-14 用户要求）。
 *
 * ⚠ 与上面的 emoji `.preset-btn` 分开：
 *   这里的图标是**位图**，40px 太小看不清车标细节，用 52px。
 *
 * ⚠⚠ 为什么必须加一圈「内描边」（实测数据支撑）：
 *   这 6 张图是**自带底色的 App 图标**，底色方向正好相反：
 *       BYD      白卡 + 红字   → 浅色背景上白底白图，看不见
 *       方程豹    黑卡 + 银标   → 深色背景上黑底黑图，看不见
 *       王朝      红卡 + 白字   → 深色下勉强
 *   所以**没有任何单一底板能同时满足 6 张**：
 *       底板 #ffffff  → BYD 对比度 16.7（看不见）
 *       底板 #1c232b  → 方程豹 对比度 18.1（看不见）
 *   最优中性底板也只能把最差项做到 ~21，依然偏低。
 *
 *   正确做法是**不靠底板、靠描边**：1px 内描边把图标边界勾出来，
 *   无论图标自己是黑是白，轮廓都清晰 —— 这是 App 图标在深色壁纸上的通用处理。
 *   描边用半透明白/黑，深浅两个主题都成立，不需要写两套。
 *
 * ⚠⚠ 2026-12-14（用户）：「品牌 LOGO preset-logo-btn 大小调整为
 *   已有图标 uploaded-btn 大小」
 *
 *   所以尺寸/内边距/图片尺寸/间距全部对齐 `.uploaded-btn`（40px 方块 + 3px 内边距）：
 *       原 52px / padding 0 / img 44px / gap 10px
 *       →  40px / padding 3px / img 100% / gap 8px
 *   两组列表在同一个小节里上下相邻，尺寸不一致会显得一大一小。
 * ------------------------------------------------------------------------- */
.preset-logo-list {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.preset-logo-btn {
  width: 40px;
  height: 40px;
  border-radius: 9px;
  border: 1px solid var(--line);
  background: var(--card2);
  cursor: pointer;
  padding: 3px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  position: relative;
}

.preset-logo-btn img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
  /* ⚠ 关键：给图片自己描一圈细边。
     白卡（BYD）在浅色底上、黑卡（方程豹）在深色底上，
     都靠这圈边勾出轮廓，不然图标的方形边界会消失。 */
  box-shadow: 0 0 0 1px rgba(127, 127, 127, 0.32);
  border-radius: 6px;
}

.preset-logo-btn.active {
  border-color: var(--accent);
  box-shadow: 0 0 0 2px var(--accent-glow, rgba(64, 158, 255, 0.25));
}

.preset-logo-btn:hover {
  border-color: var(--accent);
}

/* 品牌设置的说明提示（2026-12-14）：图片保存位置、压缩版、删除行为 */
.brand-alert {
  margin: 4px 0 14px;
  border-radius: 8px;
}

.brand-alert-lines {
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 12px;
  line-height: 1.7;
  white-space: normal;
}

.brand-alert-lines code {
  padding: 1px 5px;
  border-radius: 4px;
  background: rgba(127, 127, 127, 0.16);
  font-size: 11.5px;
  font-family: Consolas, Menlo, monospace;
}

.brand-alert-lines b {
  font-weight: 600;
}

.brand-hint {
  font-size: 12px;
  color: var(--dim);
}

.brand-preview {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  padding: 8px 14px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--card2);
}

/* 已有图标选择（2026-12-14） */
.uploaded-list {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.uploaded-btn {
  width: 40px;
  height: 40px;
  border-radius: 9px;
  border: 1px solid var(--line);
  background: var(--card2);
  cursor: pointer;
  padding: 3px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
}

.uploaded-btn:hover {
  border-color: var(--accent);
}

.uploaded-btn.active {
  border-color: var(--accent);
  box-shadow: 0 0 0 2px var(--accent-glow, rgba(64, 158, 255, .25));
}

.uploaded-btn img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

/* 删除按钮：右上角小×（2026-12-14） */
.uploaded-wrap {
  position: relative;
  display: inline-flex;
}

.uploaded-del {
  position: absolute;
  top: -6px;
  right: -6px;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  border: none;
  background: #e5484d;
  color: #fff;
  font-size: 12px;
  line-height: 1;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  padding: 0;
  opacity: 0;
  transition: opacity 0.15s;
}

.uploaded-wrap:hover .uploaded-del {
  opacity: 1;
}

.uploaded-del:hover {
  background: #c0392b;
}

.preview-icon {
  width: 34px;
  height: 34px;
  border-radius: 9px;
  /* ⚠ 2026-12-14（用户）：默认无背景 ——
     透明 PNG 不被蓝底污染，「不显示」模式也不会出现空蓝块 */
  background: transparent;
  color: #fff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 18px;
  overflow: hidden;
}

/* 文字 / emoji 图标：给蓝底，否则白字看不见 */
.preview-icon.is-text {
  background: var(--brand-gradient);
}

.preview-icon img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.preview-icon svg {
  width: 100%;
  height: 100%;
  display: block;
}

.preview-title {
  font-weight: 700;
  color: var(--text);
}

.brand-actions {
  display: flex;
  gap: 8px;
  padding-top: 4px;
}

/* 版本与更新（用户 2026-12-21：系统设置里加检查更新） */
.version-badge {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 8px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--card2);
  color: var(--sub);
  font-size: 12px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.update-desc {
  margin: 0 0 10px;
  color: var(--sub);
  font-size: 12.5px;
  line-height: 1.7;
}

.update-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.update-msg {
  font-size: 12.5px;
  color: var(--sub);
}

.update-msg.is-update_available {
  color: var(--el-color-success);
  font-weight: 600;
}

.update-msg.is-error {
  color: var(--el-color-danger);
}

.update-meta,
.update-link,
.update-hint {
  margin: 8px 0 0;
  color: var(--dim);
  font-size: 12px;
  line-height: 1.6;
}

.update-link a {
  color: var(--el-color-primary);
}
</style>
