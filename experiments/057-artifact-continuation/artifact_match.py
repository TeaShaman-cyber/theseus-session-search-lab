"""Exact link lookup in an already verified normalized accepted artifact."""
def match_message(messages,link):
    found=[]
    for msg in messages:
        if (msg.message_id,msg.canonical_message_sha256,msg.role,msg.content_type,msg.search_class)!=(link['message_id'],link['canonical'],link['role'],link['content_type'],link['search_class']):
            continue
        for source in msg.sources:
            if (source.member_name,source.capture_sequence,source.page_position,source.source_object_sha256)==(link['member_name'],link['capture_sequence'],link['page_position'],link['source_object_sha256']):
                found.append(msg.text)
    if len(found)>1:
        raise ValueError('AMBIGUOUS_SOURCE_LINK')
    return found[0] if found else None


def ref_key(ref):
    return ref['session_id'], ref['ordinal'], ref['message_id']
