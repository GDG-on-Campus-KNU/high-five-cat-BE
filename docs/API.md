# 백엔드 API

## CORS

웹 프런트엔드와 백엔드 API의 출처(Origin)가 다르면 환경 변수 `CAT_CORS_ORIGINS`에 허용할 출처를 쉼표로 구분해 설정합니다. `CAT_CORS_ORIGINS=https://web.example.com,https://preview.example.com`처럼 스킴과 호스트, 필요한 경우 포트까지만 적으며 경로와 끝 슬래시(`/`)는 생략합니다.

환경 변수를 지정하지 않으면 기본값으로 `localhost`와 `127.0.0.1`의 HTTP 포트 `3000`, `5173`을 허용하며, 값을 지정하면 기본값을 대체합니다. 허용된 출처에서는 `GET`, `POST` 메서드와 `Authorization`, `Content-Type` 헤더를 사용할 수 있습니다.

## 인증

### POST `/api/v1/auth/google`

#### 요청

Google ID 토큰을 HTTPS 요청의 JSON 본문으로 전송합니다.

```json
{"credential": "<Google ID token>"}
```

서버는 토큰의 서명, 발급자(`iss`), 대상 클라이언트 ID(`aud`), 만료 시각(`exp`)을 검증합니다. 이메일 인증이 완료(`email_verified: true`)되었고 Google Workspace 도메인(`hd`)이 `knu.ac.kr`인 계정만 허용하며, 토큰의 `sub` 클레임으로 가입 여부를 확인합니다.

#### 응답

이미 가입된 사용자에게는 HTTP `200`과 함께 7일간 유효한 서비스 액세스 토큰을 반환합니다.

```json
{
  "code": 0,
  "registered": true,
  "accessToken": "<service access token>",
  "user": {"id": 1, "nickname": "캠퍼스 산책자"}
}
```

아직 가입하지 않은 사용자에게는 HTTP `200`과 함께 10분간 유효한 가입 토큰을 반환합니다.

```json
{"code": 0, "registered": false, "signupToken": "<signup token>"}
```

### POST `/api/v1/auth/signup`

#### 요청

발급받은 가입 토큰과 사용할 닉네임을 JSON 본문으로 전송합니다. 닉네임은 앞뒤 공백을 제거한 기준 2~20자여야 하며, 다른 사용자와 중복될 수 없습니다.

```json
{"signupToken": "<signup token>", "nickname": "캠퍼스 산책자"}
```

#### 응답

가입에 성공하면 HTTP `200`과 함께 기존 회원 로그인(`POST /api/v1/auth/google`)과 동일한 형식의 응답을 반환합니다. 이미 가입을 마친 사용자가 아직 만료되지 않은 가입 토큰으로 다시 요청하더라도 닉네임 길이 조건만 통과하면 기존 계정의 로그인 응답을 그대로 반환합니다.

### GET `/api/v1/auth/me`

#### 요청

`Authorization: Bearer <accessToken>` 헤더를 포함해 요청합니다.

#### 응답

HTTP `200`과 함께 현재 로그인한 사용자의 ID와 닉네임을 반환합니다.

```json
{"code": 0, "user": {"id": 1, "nickname": "캠퍼스 산책자"}}
```

## 이미지 업로드 및 공개 조회

### POST `/api/v1/image/upload`

#### 요청

`multipart/form-data` 본문으로 `metadata` JSON 파트와 `image` 파일 파트를 전송합니다. `Authorization: Bearer <accessToken>` 헤더는 선택 사항입니다.

- **로그인 상태**(`Authorization` 헤더 포함): 사진이 공개 목록(`/api/v1/image/list`)과 본인 개인 도감(`/api/v1/encyclopedia/list`)에 모두 반영됩니다. 단, 헤더를 보냈으나 토큰이 유효하지 않거나 만료된 경우 HTTP `401`(`{"code": 17}`)을 반환합니다.
- **비로그인 상태**(`Authorization` 헤더 미포함): 사진이 최근 1시간 공개 목록(`/api/v1/image/list`)에만 노출되며 개인 도감에는 등록되지 않습니다.

위도·경도와 오차 거리는 유한한(finite) JSON 숫자여야 하며, 이미지 형식은 JPEG(`.jpg`, `.jpeg`)와 HEIC(`.heic`)를 지원합니다.

| `metadata` 필드 | 타입 | 설명 |
| --- | --- | --- |
| `latitude` | `f64` | 촬영 위치의 위도 (`-90` 이상 `90` 이하) |
| `longitude` | `f64` | 촬영 위치의 경도 (`-180` 이상 `180` 이하) |
| `accuracy` | `f64` | GPS 오차 거리(단위: 미터, 필수, `0` 이상 `10` 이하) |

```http
POST /api/v1/image/upload HTTP/1.1
Host: api.example.com
Authorization: Bearer <accessToken>
Content-Type: multipart/form-data; boundary=abc123

--abc123
Content-Disposition: form-data; name="metadata"
Content-Type: application/json

{"latitude":35.89045575,"longitude":128.612157,"accuracy":8.0}

--abc123
Content-Disposition: form-data; name="image"; filename="cat.jpg"
Content-Type: image/jpeg

<binary image data>
--abc123--
```

서버는 업로드 요청이 도착한 시각을 UTC Unix 타임스탬프(초)로 기록해 이미지 레코드의 `uploaded_at`에 저장하며, 액세스 토큰에서 확인한 촬영자 ID와 촬영 좌표가 속한 캠퍼스 구역 ID도 함께 기록합니다. 업로드된 원본으로부터 공개용(최대 512×512) JPEG와 도감용(최대 2048×2048) JPEG를 생성해 동일한 이미지 ID에 연결합니다.

AI 서버가 도감 등록 개체를 기준 확률 이상으로 판별하면 사진에 개체 ID와 확률을 연결해 최종 저장합니다. 개체를 판별하지 못했거나 분류 확률이 기준치 미만이면 저장하지 않고 요청을 종료합니다.

#### 응답

AI 서버가 콜드 부팅 중이더라도 동일한 업로드 요청 안에서 추론이 끝날 때까지 대기한 뒤 응답하므로, 프런트엔드는 별도 분기 없이 일반 업로드와 동일한 성공·실패 응답을 처리하면 됩니다. 대기하는 동안에도 백엔드는 다른 업로드와 조회 요청을 비동기로 정상 처리합니다.

저장에 성공하면 HTTP `200`과 함께 저장된 사진 ID(`imageId`) 및 판별된 개체 ID(`animalId`)를 반환합니다. 여기서 반환된 `imageId`는 공개 이미지 목록과 개인 도감 조회에서 동일하게 사용됩니다.

```json
{
  "code": 0,
  "imageId": 42,
  "animalId": 1
}
```

### GET `/api/v1/image/list`

#### 요청

별도의 파라미터나 인증 헤더 없이 호출합니다.

#### 응답

서버가 업로드 요청을 받은 시각 기준 최근 1시간 이내(정확히 1시간 전 시각 포함)의 공개 사진 목록을 반환합니다. `uploadedAt` 기준 최신순으로 정렬하며, 시각이 같으면 `imageId`가 큰 항목이 먼저 옵니다.

- `imageId` (`u32`): 이미지 조회에 사용하는 고유 ID
- `uploadedAt` (`u32`): 서버가 업로드 요청을 받은 시각 (UTC Unix 타임스탬프, 초)
- `locationId` (`u32`): 촬영 좌표가 속한 캠퍼스 구역 ID
- `animalId` (`u32`): 판별된 도감 개체 ID
- `name` (`string`): 판별된 개체 이름

```json
[
  {
    "imageId": 55,
    "uploadedAt": 1795084300,
    "locationId": 2,
    "animalId": 2,
    "name": "본관근처냥"
  },
  {
    "imageId": 42,
    "uploadedAt": 1795084200,
    "locationId": 1,
    "animalId": 1,
    "name": "정문이"
  }
]
```

### GET `/api/v1/image/content/{imageId}`

#### 요청

경로 파라미터 `imageId`에 공개 이미지 목록에서 받은 ID를 전달합니다. 공개 목록과 동일한 1시간 제한이 적용되므로, 목록 조회 시점 이후 업로드 시작 시각으로부터 1시간이 지났다면 HTTP `404`를 반환합니다.

#### 응답

HTTP `200`과 함께 최대 512×512 크기의 정사각형 JPEG 썸네일 바이너리를 반환합니다. 정사각형으로 자른 원본이 512×512보다 작으면 확대하지 않고 해당 크기 그대로 반환합니다. 응답 헤더에는 `Content-Type: application/octet-stream`과 `Content-Disposition: attachment`가 설정됩니다.

## 개인 도감

### GET `/api/v1/encyclopedia/list`

#### 요청

`Authorization: Bearer <accessToken>` 헤더를 포함해 요청합니다.

#### 응답

HTTP `200`과 함께 도감에 정식 등록된 **전체 개체 목록**(발견·미발견 포함)을 `animalId` 오름차순으로 반환합니다.

각 항목은 개체 ID(`animalId`), 이름(`name`), 종(`species`), 로그인한 사용자의 발견 여부(`discovered`), 그리고 사용자가 촬영한 해당 개체의 사진 목록(`photos`)을 담습니다. 아직 발견하지 못한 개체는 `discovered: false`와 빈 `photos` 배열(`[]`)로 반환됩니다. 각 사진의 `uploadedAt`은 서버가 업로드 요청을 받은 시각(UTC Unix 타임스탬프, 초)이며, `photos` 배열은 `uploadedAt` 최신순(동일 시각일 때는 `imageId` 내림차순)으로 정렬됩니다.

도감 카드의 대표 사진으로는 `photos[0].imageId`를 사용하며, 카드 및 타임라인에 표시할 고해상도 이미지는 `GET /api/v1/encyclopedia/{imageId}`로 조회합니다. 고양이 이름은 `resources/cats.json`의 `name` 필드에서 관리하므로, 파일을 수정한 뒤 백엔드를 재시작하면 같은 `animalId`에 연결된 기존 사진에도 새 이름이 반영됩니다.

```json
[
  {
    "animalId": 1,
    "name": "정문이",
    "species": "고양이",
    "discovered": true,
    "photos": [
      {
        "imageId": 42,
        "uploadedAt": 1795084200,
        "locationId": 1
      }
    ]
  },
  {
    "animalId": 2,
    "name": "본관근처냥",
    "species": "고양이",
    "discovered": false,
    "photos": []
  }
]
```

### GET `/api/v1/encyclopedia/{imageId}`

#### 요청

`Authorization: Bearer <accessToken>` 헤더와 함께 도감 목록의 `photos`에서 받은 `imageId`를 경로 파라미터로 전달합니다.

#### 응답

HTTP `200`과 함께 최대 2048×2048 크기의 정사각형 JPEG 바이너리를 `Content-Type: image/jpeg`로 반환합니다. 정사각형으로 자른 원본이 기준 크기보다 작으면 원래 크기 그대로 반환합니다. 본인 도감에 등록된 사진만 조회할 수 있으며, 본인 도감에 없는 사진이거나 도감용 이미지 파일이 존재하지 않으면 HTTP `404`와 `{"code": 8}`을 반환합니다.

## 랭킹

### GET `/api/v1/ranking/list`

#### 요청

별도의 파라미터나 인증 헤더 없이 호출합니다.

#### 응답

HTTP `200`과 함께 전체 등록 계정의 랭킹을 **도감 달성도순(`byDiscoveredCats`)**과 **누적 업로드 성공 횟수순(`byUploadCount`)** 두 가지 배열로 반환합니다. 비로그인 업로드는 랭킹 집계에 포함되지 않습니다.

- `byDiscoveredCats`: `discoveredCatCount` 내림차순, 동점 시 `uploadCount` 내림차순, 이어서 `userId` 오름차순으로 정렬합니다. `rank`는 `discoveredCatCount` 기준 공동 순위(예: `1, 1, 3`)입니다.
- `byUploadCount`: `uploadCount` 내림차순, 동점 시 `discoveredCatCount` 내림차순, 이어서 `userId` 오름차순으로 정렬합니다. `rank`는 `uploadCount` 기준 공동 순위(예: `1, 1, 3`)입니다.

```json
{
  "byDiscoveredCats": [
    {
      "rank": 1,
      "userId": 2,
      "nickname": "도감왕",
      "discoveredCatCount": 22,
      "uploadCount": 31
    },
    {
      "rank": 2,
      "userId": 1,
      "nickname": "캠퍼스 산책자",
      "discoveredCatCount": 13,
      "uploadCount": 40
    }
  ],
  "byUploadCount": [
    {
      "rank": 1,
      "userId": 1,
      "nickname": "캠퍼스 산책자",
      "discoveredCatCount": 13,
      "uploadCount": 40
    },
    {
      "rank": 2,
      "userId": 2,
      "nickname": "도감왕",
      "discoveredCatCount": 22,
      "uploadCount": 31
    }
  ]
}
```

## 캠퍼스 구역

### GET `/api/v1/area/list`

#### 요청

별도의 파라미터나 인증 헤더 없이 호출합니다.

#### 응답

HTTP `200`과 함께 각 구역의 `locationId`, `name`, 다각형 경계 좌표를 담은 GeoJSON `FeatureCollection`을 `Content-Type: application/geo+json`으로 반환합니다. 좌표는 `[경도, 위도]` 순서입니다.

```json
{
  "type": "FeatureCollection",
  "features": [
    {
      "type": "Feature",
      "properties": {
        "locationId": 1,
        "name": "IT 5호관"
      },
      "geometry": {
        "type": "Polygon",
        "coordinates": [[
          [127.1000, 37.5000],
          [127.1010, 37.5000],
          [127.1010, 37.5010],
          [127.1000, 37.5000]
        ]]
      }
    },
    {
      "type": "Feature",
      "properties": {
        "locationId": 2,
        "name": "공식당"
      },
      "geometry": {
        "type": "Polygon",
        "coordinates": [[
          [127.1020, 37.5000],
          [127.1030, 37.5000],
          [127.1030, 37.5010],
          [127.1020, 37.5000]
        ]]
      }
    },
    {
      "type": "Feature",
      "properties": {
        "locationId": 3,
        "name": "도서관"
      },
      "geometry": {
        "type": "Polygon",
        "coordinates": [[
          [127.1040, 37.5000],
          [127.1050, 37.5000],
          [127.1050, 37.5010],
          [127.1040, 37.5000]
        ]]
      }
    }
  ]
}
```

## API 오류 코드

비즈니스 및 처리 오류는 정수 `code` 필드를 담은 JSON 객체로 반환합니다. 단, 로그인·회원가입 요청 본문의 JSON 형식이나 필수 필드가 어긋난 경우에는 프레임워크 기본 검증 응답(HTTP `422`, `detail` 포함)을 반환합니다.

```json
{
  "code": 8
}
```

| `code` | `StatusCode` | HTTP | 엔드포인트 | 발생 조건 |
| --- | --- | --- | --- | --- |
| `1` | `INVALID_UPLOAD` | `422` | `POST /api/v1/image/upload` | multipart 형식 오류, `metadata` 또는 `image` 누락·형식 오류, 이미지 디코딩 실패 |
| `2` | `LOCATION_CHECK_FAILED` | `403` | `POST /api/v1/image/upload` | 촬영 좌표가 허용된 캠퍼스 구역에 속하지 않음 |
| `3` | `RECOGNITION_FAILED` | `422` | `POST /api/v1/image/upload` | 개체를 판별하지 못했거나 분류 확률이 기준치 미만임 |
| `3` | `RECOGNITION_FAILED` | `502` | `POST /api/v1/image/upload` | AI 서버 호출·응답 오류 또는 도감에 등록되지 않은 개체 ID 수신 |
| `4` | `IMAGE_SAVE_FAILED` | `500` | `POST /api/v1/image/upload` | 정규화된 이미지 파일을 서버 스토리지에 저장하지 못함 |
| `5` | `DATABASE_SAVE_FAILED` | `500` | `POST /api/v1/image/upload` | 이미지 메타데이터를 SQLite에 저장하지 못함 |
| `5` | `DATABASE_SAVE_FAILED` | `500` | `POST /api/v1/auth/signup` | 신규 사용자 정보를 SQLite에 저장하지 못함 |
| `6` | `GPS_INACCURATE` | `422` | `POST /api/v1/image/upload` | GPS 오차 거리(`accuracy`)가 10미터를 초과함 |
| `7` | `DATABASE_READ_FAILED` | `500` | `GET /api/v1/image/list`, `GET /api/v1/encyclopedia/list`, `GET /api/v1/encyclopedia/{imageId}`, `GET /api/v1/ranking/list` | 목록, 도감 또는 랭킹 조회에 필요한 데이터를 SQLite에서 읽지 못함 |
| `7` | `DATABASE_READ_FAILED` | `500` | `POST /api/v1/image/upload` | AI가 판별한 개체의 등록 여부를 SQLite에서 확인하지 못함 |
| `7` | `DATABASE_READ_FAILED` | `500` | `POST /api/v1/auth/google`, 인증 필요 API 공통 | 사용자 정보를 SQLite에서 읽지 못함 |
| `7` | `DATABASE_READ_FAILED` | `500` | `GET /api/v1/image/content/{imageId}` | 이미지 파일 경로를 SQLite에서 읽지 못함 |
| `8` | `IMAGE_NOT_FOUND` | `404` | `GET /api/v1/image/content/{imageId}` | 업로드 시작 후 1시간 경과, 레코드·파일 없음, 또는 저장 디렉터리 외부 경로 |
| `8` | `IMAGE_NOT_FOUND` | `404` | `GET /api/v1/encyclopedia/{imageId}` | 본인 도감에 해당 사진이 없거나 도감용 이미지 파일이 없음 |
| `9` | `INVALID_IMAGE_ID` | `422` | `GET /api/v1/image/content/{imageId}`, `GET /api/v1/encyclopedia/{imageId}` | `imageId`를 정수로 변환할 수 없거나 음수임 |
| `10` | `IMAGE_READ_FAILED` | `404` | `GET /api/v1/image/content/{imageId}`, `GET /api/v1/encyclopedia/{imageId}` | 저장된 이미지 파일을 읽는 중 I/O 오류 발생 |
| `11` | `NICKNAME_DUPLICATED` | `409` | `POST /api/v1/auth/signup` | 이미 사용 중인 닉네임임 |
| `12` | `INVALID_NICKNAME` | `422` | `POST /api/v1/auth/signup` | 닉네임 길이 등 유효성 조건을 충족하지 못함 |
| `13` | `INVALID_GOOGLE_TOKEN` | `401` | `POST /api/v1/auth/google` | Google ID 토큰이 유효하지 않거나 만료됨 |
| `14` | `GOOGLE_AUTH_FAILED` | `502` | `POST /api/v1/auth/google` | Google 공개 인증서를 가져오지 못함 |
| `15` | `EMAIL_NOT_ALLOWED` | `403` | `POST /api/v1/auth/google` | 허용된 학교 계정(`@knu.ac.kr`, 이메일 인증 완료) 조건을 충족하지 못함 |
| `16` | `INVALID_SIGNUP_TOKEN` | `401` | `POST /api/v1/auth/signup` | 가입 토큰이 유효하지 않거나 만료됨 |
| `17` | `UNAUTHORIZED` | `401` | `POST /api/v1/image/upload` (`Authorization` 헤더 포함 시), `GET /api/v1/auth/me`, `GET /api/v1/encyclopedia/list`, `GET /api/v1/encyclopedia/{imageId}` | 액세스 토큰이 없거나 유효하지 않음, 만료됨, 또는 해당 사용자를 찾을 수 없음 |
