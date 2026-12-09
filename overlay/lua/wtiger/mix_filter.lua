-- WTigerIME 混输核心滤镜：
-- 1. 前 2 码：纯出五笔一二级简码，过滤拼音与英文候选，隐藏五笔补全注释；
-- 2. 第 3 码起：放行万象拼音与完整英文词；五笔候选显示补全/末笔识别码提示；
-- 3. 拼音候选：清空万象自带声调注释，仅对单字和极点五笔词库中已有的词条显示规范五笔码，拼出的长句不显示；
-- 4. + 前缀英文模式：懒加载万象 7.1 万词英译中词表，为英文候选附加精确整词中文释义。

local ok_tables, char_tables = pcall(require, "wtiger.char_tables")
if not ok_tables or type(char_tables) ~= "table" then
    char_tables = { wubi_full = {}, pinyin_top = {}, private_wubi = {} }
end

local PINYIN_SOURCES = {
    wanxiang = true,
    wtiger_private_pinyin = true,
}

local ENGLISH_SOURCES = {
    wanxiang_english = true,
}

local WUBI_SOURCES = {
    wubi86_jidian = true,
    wtiger_private_wubi = true,
}

local en_cn_loaded = false
local en_cn_dict = {}

local function get_en_cn_dict()
    if en_cn_loaded then
        return en_cn_dict
    end
    en_cn_loaded = true
    local dirs = {}
    if rime_api and rime_api.get_user_data_dir then
        dirs[#dirs + 1] = rime_api.get_user_data_dir()
    end
    if rime_api and rime_api.get_shared_data_dir then
        dirs[#dirs + 1] = rime_api.get_shared_data_dir()
    end
    for _, dir in ipairs(dirs) do
        local f = io.open(dir .. "/lua/data/english_chinese.txt", "r")
        if f then
            for line in f:lines() do
                local word, rest = line:match("^([^\t]+)\t(.+)$")
                if word and rest then
                    local key = word:lower()
                    if not en_cn_dict[key] then
                        en_cn_dict[key] = rest:gsub("\t", "；"):gsub("\r$", "")
                    end
                end
            end
            f:close()
            break
        end
    end
    return en_cn_dict
end

local function pick_best_wubi_code(codes)
    if not codes or codes == "" then
        return nil
    end
    local best = nil
    for code in codes:gmatch("%S+") do
        if code:match("^[a-z]+$") then
            if not best or #code > #best then
                best = code
            end
        end
    end
    return best
end

local function is_pinyin_candidate(cand, phrase)
    if phrase and PINYIN_SOURCES[phrase.lang_name] then
        return true
    end
    if cand.type == "sentence" then
        return true
    end
    return false
end

local M = {}

function M.init(env)
    local dict = env.engine.schema.config:get_string("translator/dictionary") or "wubi86_jidian"
    env.wubi_rev = ReverseLookup(dict)
end

local function should_drop(raw_input, text)
    if char_tables.drop_global and char_tables.drop_global[text] then
        return true
    end
    if char_tables.drop_code and char_tables.drop_code[raw_input .. "\t" .. text] then
        return true
    end
    return false
end

local function should_demote(raw_input, text)
    if char_tables.demote_global and char_tables.demote_global[text] then
        return true
    end
    if char_tables.demote_code and char_tables.demote_code[raw_input .. "\t" .. text] then
        return true
    end
    return false
end

function M.func(input, env)
    local raw_input = env.engine.context.input or ""
    local is_en_plus = raw_input:sub(1, 1) == "+"
    local is_en_cap = raw_input:match("^[A-Z][A-Za-z._'-]*$") ~= nil
    local is_en_all_upper = is_en_cap and raw_input:match("^[A-Z][A-Z]") ~= nil
    local is_alpha = raw_input:match("^[a-z]+$") ~= nil
    local input_len = is_alpha and #raw_input or 0

    local yielded_real = false
    local deferred_demote = {}
    local deferred_raw = {}

    local function emit(c)
        yielded_real = true
        if should_demote(raw_input, c.text) then
            deferred_demote[#deferred_demote + 1] = c
        else
            yield(c)
        end
    end

    for cand in input:iter() do
        -- echo_translator 产生的 raw 候选仅在没有任何正常候选时兜底输出（避免 kwgg 混进候选栏）
        if cand.type == "raw" then
            deferred_raw[#deferred_raw + 1] = cand
            goto continue
        end

        -- 静态词库屏蔽表（~/MyDicts/dicts/drop.txt）
        if should_drop(raw_input, cand.text) then
            goto continue
        end

        local genuine = cand:get_genuine()
        local phrase = genuine and genuine:to_phrase() or nil
        local lang = phrase and phrase.lang_name or ""
        local from_pinyin = is_pinyin_candidate(cand, phrase)
        local from_english = ENGLISH_SOURCES[lang] == true
        local from_wubi = WUBI_SOURCES[lang] == true

        -- 首字母大写临时英文模式：自动保持首字母大写（前两位大写则全大写）
        if is_en_cap and from_english then
            local text = cand.text
            if is_en_all_upper then
                text = text:upper()
            else
                text = text:gsub("^%a", string.upper)
            end
            if text ~= cand.text then
                emit(ShadowCandidate(cand, cand.type, text, cand.comment))
            else
                emit(cand)
            end
            goto continue
        end

        -- + 前缀英文查词模式：为精确匹配的英文单词附加中文释义
        if is_en_plus then
            if from_english then
                local dict = get_en_cn_dict()
                local gloss = dict[cand.text:lower()]
                if gloss and gloss ~= "" then
                    emit(ShadowCandidate(cand, cand.type, cand.text, "〔" .. gloss .. "〕"))
                    goto continue
                end
            end
            emit(cand)
            goto continue
        end

        -- 前 2 码纯五笔：过滤掉所有拼音与英文候选，且清空五笔注释保持简洁
        if is_alpha and input_len <= 2 then
            if from_pinyin or from_english then
                goto continue
            end
            if from_wubi and cand.comment ~= "" then
                emit(ShadowCandidate(cand, cand.type, cand.text, ""))
            else
                emit(cand)
            end
            goto continue
        end

        -- 第 3 码起：
        if from_pinyin then
            -- 拼出的多字长句不显示五笔码，直接清空注释
            if cand.type == "sentence" then
                if cand.comment ~= "" then
                    emit(ShadowCandidate(cand, cand.type, cand.text, ""))
                else
                    emit(cand)
                end
                goto continue
            end

            -- 仅单字和极点/私有五笔词库中已有的词条显示五笔码
            local code = nil
            local text = cand.text
            if char_tables.private_wubi and char_tables.private_wubi[text] then
                code = char_tables.private_wubi[text]
            elseif utf8.len(text) == 1 and char_tables.wubi_full and char_tables.wubi_full[text] then
                code = char_tables.wubi_full[text]
            elseif env.wubi_rev then
                code = pick_best_wubi_code(env.wubi_rev:lookup(text))
            end

            local new_comment = code or ""
            if cand.comment ~= new_comment then
                emit(ShadowCandidate(cand, cand.type, cand.text, new_comment))
            else
                emit(cand)
            end
            goto continue
        end

        if from_wubi and is_alpha and input_len >= 3 then
            -- 若五笔候选本身是 3 码单字且有第 4 码末笔识别码，提示 ~末笔 方便学习
            if cand.comment == "" and input_len == 3 and utf8.len(cand.text) == 1 then
                local full = char_tables.wubi_full and char_tables.wubi_full[cand.text]
                if full and #full == 4 and full:sub(1, 3) == raw_input then
                    emit(ShadowCandidate(cand, cand.type, cand.text, "~" .. full:sub(4, 4)))
                    goto continue
                end
            end
            emit(cand)
            goto continue
        end

        emit(cand)
        ::continue::
    end

    for i = 1, #deferred_demote do
        yield(deferred_demote[i])
    end

    if not yielded_real then
        for i = 1, #deferred_raw do
            yield(deferred_raw[i])
        end
    end
end

function M.fini(env)
    env.wubi_rev = nil
end

return M
