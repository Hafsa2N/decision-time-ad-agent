## What the sample match measures (37 samples)
- simple allocations: 37/37
- engine allocations: 37/37
- engine unallocated: 37/37
- metric rows: secondary 270/270, primary 270/270

## Trap categories (scored cases)
- future limit visible in data: 142 (handled by both rules; not counted as at-risk)
- superseded outcome: 83 (handled by both rules; not counted as at-risk)
- creative rule decides: 64
- minimum outcomes: 40
- exact cost tie: 32
- indivisible block: 26
- shared cap in text: 18
- split arm needs pooling: 10
- unsigned outcome count: 2
- fixed option bundle: 2
- bounded open audit: 2

## Overlap between at-risk categories
- creative rule decides + split arm needs pooling: 1
- creative rule decides + exact cost tie: 32

## Deduplicated at-risk cases: 163
case_36, case_43, case_44, case_52, case_54, case_58, case_59, case_61, case_63, case_64, case_70, case_71, case_74, case_75, case_78, case_81, case_82, case_86, case_87, case_93, case_101, case_102, case_103, case_107, case_114, case_118, case_126, case_127, case_129, case_132, case_139, case_143, case_145, case_149, case_157, case_158, case_161, case_162, case_164, case_165, case_171, case_177, case_188, case_192, case_197, case_207, case_216, case_221, case_225, case_227, case_228, case_236, case_237, case_238, case_241, case_242, case_245, case_246, case_247, case_249, case_253, case_254, case_257, case_264, case_267, case_268, case_276, case_282, case_291, case_293, case_296, case_298, case_303, case_304, case_305, case_307, case_308, case_311, case_315, case_323, case_326, case_327, case_332, case_333, case_343, case_346, case_348, case_355, case_375, case_376, case_379, case_383, case_386, case_388, case_390, case_391, case_392, case_394, case_397, case_401, case_407, case_409, case_412, case_416, case_418, case_421, case_422, case_435, case_440, case_442, case_449, case_451, case_452, case_454, case_455, case_456, case_457, case_470, case_477, case_487, case_495, case_498, case_500, case_513, case_515, case_516, case_518, case_520, case_522, case_523, case_532, case_535, case_536, case_545, case_555, case_559, case_565, case_568, case_569, case_570, case_572, case_579, case_581, case_586, case_588, case_595, case_597, case_599, case_609, case_610, case_612, case_614, case_619, case_621, case_625, case_626, case_627, case_634, case_635, case_638, case_639, case_642, case_643

## Simple rule breaks a stated hard constraint: 19
- case_54: more than one indivisible block booked
- case_63: more than one indivisible block booked
- case_82: shared cap exceeded
- case_197: more than one indivisible block booked
- case_207: shared cap exceeded
- case_221: shared cap exceeded
- case_247: more than one indivisible block booked
- case_307: more than one indivisible block booked
- case_308: more than one indivisible block booked
- case_332: shared cap exceeded
- case_333: shared cap exceeded
- case_375: shared cap exceeded
- case_392: shared cap exceeded
- case_416: shared cap exceeded
- case_440: more than one indivisible block booked
- case_477: more than one indivisible block booked
- case_520: more than one indivisible block booked
- case_523: shared cap exceeded
- case_586: more than one indivisible block booked

## Simple rule and engine disagree before any creative check: 34
- case_54: simple {('ad_42', 'scope_336'): 71.0, ('ad_41', 'scope_336'): 89.0} -> engine {('ad_41', 'scope_336'): 150}
- case_59: simple {('ad_102', 'scope_340'): 135.0} -> engine {('ad_101', 'scope_340'): 135}
- case_63: simple {('ad_29', 'scope_345'): 62.0, ('ad_28', 'scope_345'): 83.0} -> engine {('ad_28', 'scope_345'): 131}
- case_82: simple {('ad_135', 'scope_1381'): 72.0, ('ad_136', 'scope_1382'): 53.0} -> engine {('ad_135', 'scope_1381'): 72, ('ad_136', 'scope_1382'): 38}
- case_145: simple {('ad_93', 'scope_389'): 125.0} -> engine {('ad_92', 'scope_389'): 125}
- case_197: simple {('ad_75', 'scope_417'): 69.0, ('ad_76', 'scope_417'): 86.0} -> engine {('ad_76', 'scope_417'): 142}
- case_207: simple {('ad_131', 'scope_1394'): 70.0, ('ad_132', 'scope_1395'): 50.0} -> engine {('ad_131', 'scope_1394'): 70, ('ad_132', 'scope_1395'): 35}
- case_221: simple {('ad_139', 'scope_1396'): 75.0, ('ad_140', 'scope_1397'): 55.0} -> engine {('ad_139', 'scope_1396'): 75, ('ad_140', 'scope_1397'): 40}
- case_245: simple {('ad_34', 'scope_449'): 150.0} -> engine {('ad_33', 'scope_449'): 150}
- case_247: simple {('ad_131', 'scope_451'): 53.0, ('ad_132', 'scope_451'): 67.0} -> engine {('ad_132', 'scope_451'): 107}
- case_282: simple {('ad_33', 'scope_471'): 150.0} -> engine {('ad_34', 'scope_471'): 150}
- case_291: simple {('ad_127', 'scope_475'): 160.0} -> engine {('ad_128', 'scope_475'): 160}
- case_296: simple {('ad_123', 'scope_1402'): 155.0} -> engine {('ad_124', 'scope_1402'): 155}
- case_307: simple {('ad_41', 'scope_480'): 75.0, ('ad_42', 'scope_480'): 85.0} -> engine {('ad_42', 'scope_480'): 151}
- case_308: simple {('ad_132', 'scope_482'): 55.0, ('ad_131', 'scope_482'): 65.0} -> engine {('ad_131', 'scope_482'): 112}
- case_323: simple {('ad_01', 'scope_490'): 120.0} -> engine {('ad_05', 'scope_490'): 120}
- case_332: simple {('ad_46', 'scope_1411'): 70.0, ('ad_47', 'scope_1412'): 50.0} -> engine {('ad_46', 'scope_1411'): 70, ('ad_47', 'scope_1412'): 35}
- case_333: simple {('ad_72', 'scope_1413'): 85.0, ('ad_71', 'scope_1414'): 65.0} -> engine {('ad_72', 'scope_1413'): 85, ('ad_71', 'scope_1414'): 50}
- case_343: simple {('ad_81', 'scope_500'): 160.0} -> engine {('ad_82', 'scope_500'): 160}
- case_346: simple {('ad_92', 'scope_504'): 125.0} -> engine {('ad_93', 'scope_504'): 125}
- case_375: simple {('ad_113', 'scope_1415'): 82.0, ('ad_114', 'scope_1416'): 63.0} -> engine {('ad_113', 'scope_1415'): 82, ('ad_114', 'scope_1416'): 48}
- case_392: simple {('ad_24', 'scope_1421'): 80.0, ('ad_25', 'scope_1422'): 60.0} -> engine {('ad_24', 'scope_1421'): 80, ('ad_25', 'scope_1422'): 45}
- case_416: simple {('ad_107', 'scope_1429'): 80.0, ('ad_108', 'scope_1430'): 60.0} -> engine {('ad_107', 'scope_1429'): 80, ('ad_108', 'scope_1430'): 45}
- case_440: simple {('ad_28', 'scope_556'): 65.0, ('ad_29', 'scope_556'): 80.0} -> engine {('ad_29', 'scope_556'): 138}
- case_470: simple {('ad_101', 'scope_564'): 135.0} -> engine {}
- case_477: simple {('ad_13', 'scope_568'): 57.0, ('ad_12', 'scope_568'): 73.0} -> engine {('ad_12', 'scope_568'): 116}
- case_518: simple {('ad_128', 'scope_594'): 160.0} -> engine {('ad_127', 'scope_594'): 160}
- case_520: simple {('ad_12', 'scope_596'): 60.0, ('ad_13', 'scope_596'): 70.0} -> engine {('ad_13', 'scope_596'): 123}
- case_523: simple {('ad_85', 'scope_1439'): 70.0, ('ad_86', 'scope_1440'): 50.0} -> engine {('ad_85', 'scope_1439'): 70, ('ad_86', 'scope_1440'): 35}
- case_532: simple {('ad_09', 'scope_1441'): 125.0} -> engine {('ad_11', 'scope_1441'): 125}
- case_569: simple {('ad_50', 'scope_1444'): 125.0} -> engine {('ad_51', 'scope_1444'): 125}
- case_586: simple {('ad_76', 'scope_638'): 73.0, ('ad_75', 'scope_638'): 82.0} -> engine {('ad_75', 'scope_638'): 139}
- case_626: simple {('ad_82', 'scope_649'): 160.0} -> engine {('ad_81', 'scope_649'): 160}
- case_642: simple {('ad_107', 'scope_1462'): 140.0} -> engine {('ad_191', 'scope_1462'): 140}
