"""Shared matching for unified group and personal chat pickers."""
import calendar
import unicodedata

SYSTEM_ACCOUNTS = frozenset({
    'weixin', 'fmessage', 'medianote', 'floatbottle', 'qmessage', 'tmessage',
    'qqmail', 'lbsapp', 'shakeapp', 'newsapp', 'blogapp', 'facebookapp',
    'masssendapp', 'feedsapp', 'voipapp', 'voiceinputapp', 'officialaccounts',
    'helper_entry', 'pc_share', 'cardpackage', 'voicevoipapp', 'linkedinplugin',
    'notifymessage', 'brandsessionholder', 'brandservicesessionholder',
    'notification_messages', 'appbrandcustomerservicemsg', 'appbrand_notify_message',
    'opencustomerservicemsg', 'wxid_wi_1d142z0zdj03',
})


def is_group_chat(uid):
    return str(uid or '').endswith('@chatroom')


def is_personal_contact(uid, row=None, active_sessions=()):
    uid = str(uid or '').strip()
    if not uid or is_group_chat(uid) or uid.startswith(('#id:', 'gh_', 'holder_')):
        return False
    if uid in SYSTEM_ACCOUNTS or uid.endswith(('@app', '@kefu.openim', '@pay')):
        return False
    row = row if isinstance(row, dict) else {}
    try:
        if int(row.get('delete_flag') or 0) != 0:
            return False
        if (int(row.get('verify_flag') or 0) & 8) != 0:
            return False
    except (TypeError, ValueError):
        pass
    if uid == 'filehelper' or uid in active_sessions:
        return True
    if row.get('_table', 'contact') != 'contact':
        return False
    local_type = row.get('local_type')
    if local_type is None:
        return True
    try:
        return (int(local_type) & 1) == 1
    except (TypeError, ValueError):
        return False


def normalize_name(value):
    value = unicodedata.normalize('NFKC', str(value or '')).casefold()
    return ''.join(char for char in value
                   if not char.isspace() and unicodedata.category(char) != 'Cf')


def group_catalog(people, sessions=(), keep_ids=()):
    chats, aliases = {}, {}
    active = set(sessions or ())
    retained = set(keep_ids or ())
    for uid, row in people.items():
        row = row if isinstance(row, dict) else {'nick_name': str(row)}
        if not (is_group_chat(uid) or uid in retained or is_personal_contact(uid, row, active)):
            continue
        names = list(dict.fromkeys(str(row[key]).strip() for key in ('remark', 'nick_name', 'alias')
                                   if row.get(key) and str(row[key]).strip()))
        if uid == 'filehelper' and not names:
            names = ['文件传输助手']
        chats[uid] = names[0] if names else uid
        aliases[uid] = names
    for uid in active | retained:
        if uid not in chats and (is_group_chat(uid) or is_personal_contact(uid, {}, active | {uid})):
            name = '文件传输助手' if uid == 'filehelper' else uid
            chats[uid] = name
            aliases[uid] = [name] if name != uid else []
    return chats, aliases


def matching_groups(groups, aliases, query):
    terms = [normalize_name(word) for word in query.split()]
    terms = [word for word in terms if word]
    matches = []
    for uid, name in groups.items():
        fields = [normalize_name(value) for value in [uid, name, *aliases.get(uid, [])]]
        if all(any(term in field for field in fields) for term in terms):
            matches.append((uid, name))
    return sorted(matches, key=lambda item: (normalize_name(item[1]), item[0]))


def month_before(value):
    year, month = (value.year - 1, 12) if value.month == 1 else (value.year, value.month - 1)
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)
