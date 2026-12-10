# Images and signed media

Images from the knowledge base can appear under an answer. They are served only with a short-lived signature, so they cannot be hot-linked or bulk-scraped.

```mermaid
sequenceDiagram
    autonumber
    participant W as Widget
    participant G as Gateway
    participant P as Pipeline
    participant C as SignedTokenCodec
    participant M as Media folder
    W->>G: POST /v1/chat
    G->>P: ChatTurn
    P-->>G: reply with image_ids (linked to cited passages, approved only)
    G->>G: Re-check each id is still approved, read its caption
    loop each image
        G->>C: issue(MEDIA, {image_id, bot_id, sid}, ttl = session remaining)
        C-->>G: signed token
    end
    G-->>W: images [{url: /v1/media/{id}?sig=token, caption}]
    W->>G: GET /v1/media/{id}?sig=token
    G->>C: verify(MEDIA, token)
    alt valid, not expired, same image id
        G->>M: read file
        G-->>W: image bytes
    else bad or expired signature
        G-->>W: empty 404 (a forged signature also scores tampering, 10)
    end
```

## Rules

- Only images in state `approved` and **linked to a cited passage** can be returned. The output validator checks the link, and the chat route checks again that each image is still approved before it signs a URL.
- The signed token has the `media` audience, so a session key cannot be used as a media signature and the other way round.
- The signature expires with the session, so a copied URL stops working.
- Tampered, forged or mismatched signatures score 10 points. An expired signature or an ended session is refused with the same empty `404` and no score.
- Media is served with `nosniff` and a locked-down CSP. SVG is never accepted at upload, so an image can never carry script.

## What the widget does

The widget renders the `images` array under the answer as thumbnails with their captions. Clicking one enlarges it.

## Logos and bubble icons

Bot logos and bubble icons are served from `GET /media/{public_id}/logo` and `GET /media/{public_id}/bubble-icon` (the bot's public id) without a signature, because they are public by nature. They are cached for 5 minutes and sent with a CSP that forbids scripts, so even an odd image file cannot run anything.

## Dashboard previews

Admins see images through the admin API (`GET /images/{image_id}/file` and `GET /media/{media_id}`), behind admin login. These are never available publicly.
