-- WTigerIME 统一双向自动造词（2~5 字纯中文）：
-- 无论通过纯五笔、纯万象拼音还是混打上屏的 2~5 字新词，均在确认第 2 次出现后（防口水词），
-- 同步写入 wubi86_jidian.userdb（标准86四码规则）与 wanxiang.userdb（带调最高频拼音）。

local ok_tables, char_tables = pcall(require, "wtiger.char_tables")
if not ok_tables or type(char_tables) ~= "table" then
    char_tables = { wubi_full = {}, pinyin_top = {}, private_wubi = {} }
end

local MAX_LEN = 5
local MIN_LEN = 2
local COMBO_WINDOW_SEC = 6
local SEEN_LIMIT = 500

local function split_hanzi(text)
    if not text or text == "" then
        return nil
    end
    local chars = {}
    for _, cp in utf8.codes(text) do
        if not ((cp >= 0x4E00 and cp <= 0x9FFF) or
                (cp >= 0x3400 and cp <= 0x4DBF) or
                (cp >= 0x20000 and cp <= 0x2EBEF)) then
            return nil
        end
        chars[#chars + 1] = utf8.char(cp)
    end
    return chars
end

-- 标准 86 五笔词组取码规则：2字 AaAbBaBb | 3字 AaBaCaCb | 4~5字 AaBaCaZa
local function encode_wubi86(chars)
    local n = #chars
    if n < 2 or n > MAX_LEN then
        return nil
    end
    local full = char_tables.wubi_full
    if not full then
        return nil
    end
    local codes = {}
    for i = 1, n do
        local c = full[chars[i]]
        if not c or #c == 0 then
            return nil
        end
        codes[i] = c
    end
    if n == 2 then
        if #codes[1] < 2 or #codes[2] < 2 then return nil end
        return codes[1]:sub(1, 2) .. codes[2]:sub(1, 2)
    elseif n == 3 then
        if #codes[3] < 2 then return nil end
        return codes[1]:sub(1, 1) .. codes[2]:sub(1, 1) .. codes[3]:sub(1, 2)
    else
        return codes[1]:sub(1, 1) .. codes[2]:sub(1, 1) .. codes[3]:sub(1, 1) .. codes[n]:sub(1, 1)
    end
end

-- 万象 Base 词库最高频带调拼音（多音字取最高频读音）
local function encode_wanxiang_pinyin(chars)
    local n = #chars
    if n < 2 or n > MAX_LEN then
        return nil
    end
    local py_map = char_tables.pinyin_top
    if not py_map then
        return nil
    end
    local syllables = {}
    for i = 1, n do
        local s = py_map[chars[i]]
        if not s or s == "" then
            return nil
        end
        syllables[i] = s
    end
    return table.concat(syllables, " ") .. " "
end

local function has_wubi_code(rev, text, target_code)
    if not rev then return false end
    local existing = rev:lookup(text)
    if not existing or existing == "" then return false end
    for c in existing:gmatch("%S+") do
        if c == target_code then return true end
    end
    return false
end

local function sync_word(env, word, chars)
    if not env.seen[word] then
        if env.seen_count >= SEEN_LIMIT then
            env.seen = {}
            env.seen_count = 0
        end
        env.seen[word] = 1
        env.seen_count = env.seen_count + 1
        return
    end
    env.seen[word] = env.seen[word] + 1
    if env.seen[word] < 2 then
        return
    end

    -- 1. 同步写入五笔用户库（若基础词库中尚无该四码词条）
    if env.wubi_mem then
        local wb_code = encode_wubi86(chars)
        if wb_code and not has_wubi_code(env.wubi_rev, word, wb_code) then
            pcall(function()
                local entry = DictEntry()
                entry.text = word
                entry.weight = 1
                entry.custom_code = wb_code .. " "
                env.wubi_mem:update_userdict(entry, 1, "")
            end)
        end
    end

    -- 2. 同步写入万象拼音用户库（带调最高频音节）
    if env.py_mem then
        local py_code = encode_wanxiang_pinyin(chars)
        if py_code then
            pcall(function()
                local entry = DictEntry()
                entry.text = word
                entry.weight = 1
                entry.custom_code = py_code
                env.py_mem:update_userdict(entry, 1, "")
            end)
        end
    end
end

local function on_commit(ctx, env)
    local text = ctx:get_commit_text() or ""
    local chars = split_hanzi(text)
    local now = os.time()

    if not chars then
        env.buf_chars = {}
        env.last_time = 0
        return
    end

    local n = #chars
    if n >= MIN_LEN and n <= MAX_LEN then
        sync_word(env, text, chars)
    end

    -- 支持「前五笔 + 后拼音」或连续分次上屏的 2~5 字拼接造词
    if env.last_time > 0 and (now - env.last_time) <= COMBO_WINDOW_SEC and #env.buf_chars > 0 then
        local combined = {}
        for i = 1, #env.buf_chars do combined[#combined + 1] = env.buf_chars[i] end
        for i = 1, n do combined[#combined + 1] = chars[i] end
        local total = #combined
        if total >= MIN_LEN and total <= MAX_LEN then
            sync_word(env, table.concat(combined), combined)
            env.buf_chars = combined
        else
            env.buf_chars = (n <= MAX_LEN) and chars or {}
        end
    else
        env.buf_chars = (n <= MAX_LEN) and chars or {}
    end
    env.last_time = now
end

local M = {}

function M.init(env)
    env.seen = {}
    env.seen_count = 0
    env.buf_chars = {}
    env.last_time = 0

    local dict = env.engine.schema.config:get_string("translator/dictionary") or "wubi86_jidian"
    env.wubi_rev = ReverseLookup(dict)

    local ok_wb, wb_mem = pcall(function()
        return Memory(env.engine, env.engine.schema)
    end)
    env.wubi_mem = ok_wb and wb_mem or nil

    local ok_py, py_mem = pcall(function()
        return Memory(env.engine, env.engine.schema, "py")
    end)
    env.py_mem = ok_py and py_mem or nil

    env.commit_conn = env.engine.context.commit_notifier:connect(function(ctx)
        on_commit(ctx, env)
    end)
end

function M.func(input, _env)
    for cand in input:iter() do
        yield(cand)
    end
end

function M.fini(env)
    if env.commit_conn then
        pcall(function() env.commit_conn:disconnect() end)
        env.commit_conn = nil
    end
    if env.wubi_mem then
        pcall(function() env.wubi_mem:disconnect() end)
        env.wubi_mem = nil
    end
    if env.py_mem then
        pcall(function() env.py_mem:disconnect() end)
        env.py_mem = nil
    end
    env.wubi_rev = nil
end

return M
