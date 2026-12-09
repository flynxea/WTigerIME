-- WTigerIME 智能五笔自动上屏处理器（选项 B + 智能五码顶字上屏）：
-- 1. 四码唯一自动上屏：刚键入第 4 个小写字母、五笔唯一命中（无重码五笔词/快捷短语/Emoji/精确4字母英文词），
--    且这 4 码不可能是合法普通话全拼或全拼前缀（如 kwgg/wqvb 自动上屏；gong/niha/beij/xion 等待继续输入）。
-- 2. 智能五码顶字上屏：当前已是 4 码且首选为五笔词、该 4 码不是合法全拼前缀、
--    且「这 4 码 + 第 5 键」不是英文词典前缀（如 pyth+o -> python 不顶屏）时，
--    敲下第 5 个小写字母自动将 4 码首选顶上屏，并把第 5 键作为新词第 1 码。

local ok_tables, char_tables = pcall(require, "wtiger.char_tables")
if not ok_tables or type(char_tables) ~= "table" then
    char_tables = { pinyin_syllables = {}, pinyin_prefixes = {}, shortcut_prefixes = {} }
end

local function is_shortcut_prefix(code)
    return char_tables.shortcut_prefixes ~= nil and char_tables.shortcut_prefixes[code] == true
end

local WUBI_SOURCES = {
    wubi86_jidian = true,
    wtiger_private_wubi = true,
}

local BLOCKING_SECOND_SOURCES = {
    wubi86_jidian = true,
    wtiger_private_wubi = true,
    wtiger_private_shortcuts = true,
    wanxiang_english = true,
}

-- 精准判断 4 字母串是否可能为「0个或多个完整标准普通话音节 + 1个合法音节前缀」
local function is_valid_pinyin_prefix(code)
    local syls = char_tables.pinyin_syllables
    local prefs = char_tables.pinyin_prefixes
    if not syls or not prefs then
        return false
    end
    local n = #code
    local dp = { [0] = true }
    for i = 0, n - 1 do
        if dp[i] then
            if prefs[code:sub(i + 1, n)] then
                return true
            end
            for j = i + 1, n do
                if syls[code:sub(i + 1, j)] then
                    dp[j] = true
                end
            end
        end
    end
    return dp[n] == true
end

local function is_english_prefix(env, code)
    if not env.en_mem then
        return false
    end
    local ok, found = pcall(function()
        return env.en_mem:dict_lookup(code, true, 1)
    end)
    return ok and found == true
end

local function get_active_four_code_wubi(ctx)
    local inp = ctx.input or ""
    if #inp ~= 4 or not inp:match("^[a-z][a-z][a-z][a-z]$") then
        return nil
    end
    local comp = ctx.composition
    if not comp or comp:empty() then
        return nil
    end
    local seg = comp:back()
    if not seg or not seg:has_tag("abc") or seg.start ~= 0 or seg._end ~= 4 then
        return nil
    end
    local c0 = seg:get_candidate_at(0)
    if not c0 or c0.type == "completion" then
        return nil
    end
    local g0 = c0:get_genuine()
    local p0 = g0 and g0:to_phrase() or nil
    if not p0 or not WUBI_SOURCES[p0.lang_name] then
        return nil
    end
    return inp, seg
end

local function commit_first_candidate(ctx, env)
    env.committing = true
    pcall(function()
        ctx:confirm_current_selection()
        if ctx:is_composing() then
            ctx:commit()
        end
    end)
    env.committing = false
end

local M = {}

local function on_context_update(ctx, env)
    if not env.pending_check or env.committing then
        return
    end
    env.pending_check = false

    if ctx:get_option("ascii_mode") then
        return
    end

    local inp, seg = get_active_four_code_wubi(ctx)
    if not inp then
        return
    end

    -- 四码唯一检查：第 2 候选若是五笔词、快捷短语、精确英文词或 Emoji，则等待用户选择
    local c1 = seg:get_candidate_at(1)
    if c1 then
        if c1.type == "simplified" then
            return
        end
        local g1 = c1:get_genuine()
        local p1 = g1 and g1:to_phrase() or nil
        if p1 and BLOCKING_SECOND_SOURCES[p1.lang_name] then
            return
        end
    end

    if is_valid_pinyin_prefix(inp) or is_shortcut_prefix(inp) then
        return
    end

    commit_first_candidate(ctx, env)
end

function M.init(env)
    env.pending_check = false
    env.committing = false
    local ok, mem = pcall(function()
        return Memory(env.engine, env.engine.schema, "en_exact")
    end)
    env.en_mem = ok and mem or nil
    env.update_conn = env.engine.context.update_notifier:connect(function(ctx)
        on_context_update(ctx, env)
    end)
end

function M.func(key, env)
    if key:release() then
        return 2
    end
    local ctx = env.engine.context
    local is_lower_letter = (not key:ctrl() and not key:alt() and not key:super()
        and key.keycode >= 97 and key.keycode <= 122)

    if is_lower_letter and not ctx:get_option("ascii_mode") then
        -- 智能五码顶字上屏：当前已是 4 码非拼音五笔首选，敲第 5 键且不构成英文词前缀时顶上屏
        local inp = get_active_four_code_wubi(ctx)
        if inp and not is_valid_pinyin_prefix(inp) then
            local ch = string.char(key.keycode)
            local five = inp .. ch
            if not is_english_prefix(env, five) and not is_shortcut_prefix(five) then
                env.pending_check = false
                commit_first_candidate(ctx, env)
                return 2
            end
        end
        env.pending_check = true
    else
        env.pending_check = false
    end
    return 2
end

function M.fini(env)
    if env.update_conn then
        pcall(function() env.update_conn:disconnect() end)
        env.update_conn = nil
    end
    if env.en_mem then
        pcall(function() env.en_mem:disconnect() end)
        env.en_mem = nil
    end
end

return M
