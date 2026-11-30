# AI 서버 API

백엔드는 업로드 요청의 사용자 인증, 위치 검증, 이미지 정규화를 마친 뒤 AI 서버에 개체 판별을 요청합니다. AI 서버는 전송받은 사진 한 장의 판별 결과를 동일한 요청 안에서 응답하며, 이후 파일 저장과 도감 반영은 백엔드가 담당합니다.

## POST `/api/v1/identify`

### 요청

요청은 HTTPS로 전송하며, 로컬 모의(Mock) 서버를 사용할 때만 루프백 HTTP를 허용합니다. `Authorization: Bearer <serviceToken>` 헤더에는 백엔드와 AI 서버가 공유하는 서비스 토큰을 담고, 본문에는 이미지 정규화 단계에서 생성한 최대 512×512 크기의 정사각형 JPEG 바이너리 한 장을 `Content-Type: image/jpeg`로 전송합니다.

```bash
curl --request POST "${AI_BASE_URL}/api/v1/identify" \
  --header "Authorization: Bearer ${AI_SERVICE_TOKEN}" \
  --header "Content-Type: image/jpeg" \
  --data-binary @photo-512.jpg
```

### 응답

추론을 정상적으로 마치면 HTTP `200`과 함께 `application/json` 본문을 반환합니다.

| 필드 | 타입 | 설명 |
| --- | --- | --- |
| `code` | 정수 | 추론 완료 시 `0` |
| `animalId` | `u32` 또는 `null` | 분류 확률이 가장 높은 개체의 도감 ID |
| `probability` | `f64` 또는 `null` | 해당 개체로 분류될 확률 (`0` 이상 `1` 이하의 유한한 숫자) |

판별된 개체 후보가 있으면 해당 개체의 분류 확률을 반환합니다. 임베딩 벡터나 유사도 점수는 이 필드에 사용할 수 없으며, 판별할 수 있는 개체가 없을 때는 `animalId`와 `probability` 모두 `null`을 반환합니다.

개체 ID는 `resources/cats.json`에 정의된 `animalId` 기준을 따릅니다. 백엔드와 로컬 모의 AI 서버는 기본적으로 이 파일의 ID 목록을 사용하지만, 환경 변수 `AI_ANIMAL_IDS`가 설정된 환경에서는 해당 목록을 우선 적용합니다. 예를 들어 `6`번 개체를 분류 결과로 허용하려면 `AI_ANIMAL_IDS` 설정에도 `6`이 포함되어야 합니다.

```json
{
  "code": 0,
  "animalId": 1,
  "probability": 0.94
}
```

### 오류 코드

오류 응답 본문은 `{"code": 정수}` 형식의 JSON으로 반환합니다.

| `code` | HTTP | 발생 조건 |
| --- | --- | --- |
| `1` | `401` | 서비스 토큰이 없거나 유효하지 않음 (`WWW-Authenticate: Bearer` 헤더 포함) |
| `2` | `415` | 요청의 `Content-Type`이 `image/jpeg`가 아님 |
| `3` | `422` | 본문이 비어 있거나, JPEG 디코딩에 실패했거나, 이미지 크기가 규격에 맞지 않음 |
| `4` | `500` | 모델 추론 중 내부 오류 발생 |
| `5` | `503` | 서비스가 일시적으로 요청을 처리할 수 없음 (정상적인 콜드 부팅 중에는 요청을 거부하지 않고 대기시킴) |

백엔드는 AI 서버 요청에 응답 제한 시간(타임아웃)을 적용합니다. 연결 실패, 시간 초과, AI 서버 오류 응답, 응답 형식 불일치, 또는 도감에 등록되지 않은 `animalId` 수신 시 백엔드는 클라이언트의 업로드 요청에 HTTP `502`와 `{"code": 3}`(`RECOGNITION_FAILED`)을 반환합니다.
