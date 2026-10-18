import sys
from pathlib import Path
import pytest
pd=pytest.importorskip('pandas')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from validate_cpi_implied_regimes import training_mean_weight,audited_clock


def test_static_prior_control_is_fixed_before_test_year():
    f=pd.DataFrame({'is_cpi':True,'EWMA_EVENT':[.01,.02,.2],
        'VIX30_EVENT':[.01,.02,.5],'VIX9D_EVENT':[.01,.02,.7],
        'minimum_return':[-.01,-.02,-.8]},index=pd.to_datetime(['2018-01-10','2019-01-10','2020-01-10']))
    fit={'standardized_quantiles':{'VIX30_EVENT':-2.}}
    assert training_mean_weight(f,2020,fit)==pytest.approx(.375)
    f.loc['2020-01-10',['VIX30_EVENT','minimum_return']]=[1e6,-100.]
    assert training_mean_weight(f,2020,fit)==pytest.approx(.375)


def test_clock_profile_is_bound_to_audited_capture_bytes(tmp_path):
    import hashlib
    path=tmp_path/'SPXUSD_2018.zip';path.write_bytes(b'capture1')
    clock_map={'files':{path.name:{'profile':'NEW_YORK','sha256':hashlib.sha256(path.read_bytes()).hexdigest()}}}
    assert audited_clock(path,clock_map)=='NEW_YORK'
    path.write_bytes(b'new capture')
    with pytest.raises(ValueError,match='different source bytes'):audited_clock(path,clock_map)
